import os
import time
import shutil
import logging
import threading
from typing import Dict, Any

from dotenv import load_dotenv
load_dotenv()

logger = logging.getLogger("cache_manager")

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_CACHE_DIR = os.path.join(BASE_DIR, "cache")

CACHE_DIR = os.getenv("MEDIA_CACHE_DIR", DEFAULT_CACHE_DIR)
MAX_CACHE_GB = float(os.getenv("MEDIA_CACHE_MAX_GB", "3.0"))
MAX_CACHE_FILES = int(os.getenv("MEDIA_CACHE_MAX_FILES", "50"))
MAX_CACHE_AGE_HOURS = int(os.getenv("MEDIA_CACHE_MAX_AGE_HOURS", "48"))

os.makedirs(CACHE_DIR, exist_ok=True)


def touch_file(file_path: str) -> None:
    """Actualiza el tiempo de acceso (atime) para LRU preservando mtime para TTL."""
    if file_path and os.path.exists(file_path):
        try:
            st = os.stat(file_path)
            os.utime(file_path, (time.time(), st.st_mtime))
        except OSError:
            pass


def get_cache_stats() -> Dict[str, Any]:
    """Retorna métricas del uso actual de almacenamiento en caché."""
    total_bytes = 0
    file_count = 0
    if os.path.exists(CACHE_DIR):
        for root, _, files in os.walk(CACHE_DIR):
            for f in files:
                fp = os.path.join(root, f)
                try:
                    total_bytes += os.path.getsize(fp)
                    file_count += 1
                except OSError:
                    pass

    free_gb = 0.0
    try:
        _, _, free_disk = shutil.disk_usage(CACHE_DIR)
        free_gb = round(free_disk / (1024 * 1024 * 1024), 2)
    except Exception:
        pass

    return {
        "cache_dir": CACHE_DIR,
        "total_files": file_count,
        "total_bytes": total_bytes,
        "total_mb": round(total_bytes / (1024 * 1024), 2),
        "total_gb": round(total_bytes / (1024 * 1024 * 1024), 3),
        "max_gb": MAX_CACHE_GB,
        "max_files": MAX_CACHE_FILES,
        "max_age_hours": MAX_CACHE_AGE_HOURS,
        "disk_free_gb": free_gb
    }


def clean_temp_files() -> int:
    """Elimina descargas parciales, archivos temporales o huérfanos (> 5 min)."""
    if not os.path.exists(CACHE_DIR):
        return 0

    now = time.time()
    deleted = 0
    for fname in os.listdir(CACHE_DIR):
        if fname.startswith(("temp_", "raw_")) or fname.endswith((".part", ".ytdl", ".tmp", ".tmp.mp4")) or ".tmp." in fname:
            fpath = os.path.join(CACHE_DIR, fname)
            try:
                if (now - os.path.getmtime(fpath)) > 300:
                    os.remove(fpath)
                    deleted += 1
                    logger.info(f"Temporal huérfano eliminado: {fname}")
            except FileNotFoundError:
                pass
            except Exception as e:
                logger.warning(f"No se pudo eliminar temporal {fname}: {e}")
    return deleted


def prune_cache(target_ratio: float = 0.75) -> Dict[str, Any]:
    """
    Poda la caché aplicando:
    1. Limpieza de archivos temporales/huérfanos.
    2. TTL: Elimina archivos con antigüedad superior a MAX_CACHE_AGE_HOURS.
    3. LRU: Si se supera el límite de tamaño o archivos, elimina los menos recientemente usados
       hasta situarse en el ratio objetivo (75% por defecto para evitar thrashing).
    """
    if not os.path.exists(CACHE_DIR):
        return {"deleted_files": 0, "freed_mb": 0.0}

    now = time.time()
    max_bytes = int(MAX_CACHE_GB * 1024 * 1024 * 1024)
    max_age_seconds = MAX_CACHE_AGE_HOURS * 3600

    deleted_count = clean_temp_files()
    freed_bytes = 0

    media_files = []
    total_bytes = 0

    for fname in os.listdir(CACHE_DIR):
        fpath = os.path.join(CACHE_DIR, fname)
        if not os.path.isfile(fpath) or fname.startswith("."):
            continue

        try:
            sz = os.path.getsize(fpath)
            mtime = os.path.getmtime(fpath)
            atime = os.path.getatime(fpath)

            # TTL check
            if (now - mtime) > max_age_seconds:
                os.remove(fpath)
                deleted_count += 1
                freed_bytes += sz
                logger.info(f"Caché TTL: eliminado por antigüedad {fname} ({round(sz/(1024*1024), 2)} MB)")
                continue

            media_files.append({
                "path": fpath,
                "name": fname,
                "size": sz,
                "atime": atime,
                "mtime": mtime
            })
            total_bytes += sz
        except OSError:
            pass

    # Aplicar LRU si se sobrepasa la cuota de espacio o número de archivos
    if total_bytes > max_bytes or len(media_files) > MAX_CACHE_FILES:
        logger.info(f"Iniciando LRU cache evictions: total={round(total_bytes/(1024*1024), 2)} MB, files={len(media_files)}")
        # Ordenar de menor atime a mayor (los más antiguos en acceso se descartan primero)
        media_files.sort(key=lambda x: x["atime"])

        target_bytes = int(max_bytes * target_ratio)
        target_files = int(MAX_CACHE_FILES * target_ratio)
        remaining_files = len(media_files)

        for item in media_files:
            if total_bytes <= target_bytes and remaining_files <= target_files:
                break
            try:
                os.remove(item["path"])
                total_bytes -= item["size"]
                freed_bytes += item["size"]
                deleted_count += 1
                remaining_files -= 1
                logger.info(f"LRU Eviction: eliminado {item['name']} ({round(item['size']/(1024*1024), 2)} MB)")
            except Exception as e:
                logger.warning(f"Error borrando archivo en LRU {item['name']}: {e}")

    result = {
        "deleted_files": deleted_count,
        "freed_mb": round(freed_bytes / (1024 * 1024), 2),
        "remaining_files": len(os.listdir(CACHE_DIR)),
        "remaining_mb": round(total_bytes / (1024 * 1024), 2)
    }
    if deleted_count > 0:
        logger.info(f"Poda de caché completada: {result}")
    return result


def schedule_cache_prune() -> None:
    """Ejecuta prune_cache en un hilo secundario para no bloquear respuestas de Alexa."""
    t = threading.Thread(target=prune_cache, daemon=True, name="CachePruneThread")
    t.start()
