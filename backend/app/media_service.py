import colorsys
import itertools
import json
import logging
import os
import queue
import re
import subprocess
import tempfile
import threading
from collections import OrderedDict
from typing import Dict, List, Optional

import requests
import yt_dlp
from dotenv import load_dotenv

load_dotenv()

from app.cache_manager import CACHE_DIR, schedule_cache_prune, touch_file
from app.query_optimizer import (
    build_search_query,
    clean_display_title,
    clean_voice_query,
    normalize_thumbnail_url,
    normalize_track_title,
    pick_best_thumbnail,
    rank_search_candidates,
)

logger = logging.getLogger("media_service")
logging.basicConfig(level=logging.INFO)

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_COOKIES = os.path.join(BASE_DIR, "cookies.txt")

PUBLIC_URL_BASE = os.getenv("MEDIA_PUBLIC_URL", "http://localhost:8000/media").rstrip("/")
COOKIES_FILE = os.getenv("COOKIES_FILE", DEFAULT_COOKIES)
POT_PROVIDER_URL = os.getenv("POT_PROVIDER_URL", "http://127.0.0.1:4416")
MAX_POOL_SIZE = 100
MAX_THUMB_CACHE_SIZE = 200
MAX_VIDEO_LOCKS = 200
DEFAULT_BACKDROP_COLOR = "#0B0F17"
BLACK_24FPS_TEMPLATE_PATH = os.path.join(tempfile.gettempdir(), "vortex_black_320x180_24fps.mp4")


def get_valid_cookie_file(cookie_path: str) -> Optional[str]:
    """Verifica si el archivo de cookies existe y tiene formato Netscape válido."""
    if not cookie_path or not os.path.exists(cookie_path):
        return None
    try:
        if os.path.getsize(cookie_path) < 50:
            return None
        with open(cookie_path, "r", encoding="utf-8", errors="ignore") as f:
            for line in f:
                line = line.strip()
                if line and not line.startswith("#") and "\t" in line:
                    return cookie_path
    except Exception:
        return None
    return None


class MediaService:
    """Servicio de búsqueda, Mix RD de YouTube, carátulas HD y caché audio/MP4 ligero."""

    def __init__(self):
        valid_cookie = get_valid_cookie_file(COOKIES_FILE)
        self.ydl_opts_base = {
            "quiet": True,
            "no_warnings": True,
            "cookiefile": valid_cookie,
            "extractor_args": {
                "youtube": {
                    # Evita "web" directo por bug UnboundLocalError (new_player_ytcfg) en yt-dlp 2026.12.06.
                    "player_client": ["default"]
                },
                "youtubepot-bgutilhttp": {
                    "base_url": [POT_PROVIDER_URL]
                }
            }
        }
        self._rd_mix_pool: "OrderedDict[str, List[Dict]]" = OrderedDict()
        self._artist_suggestion_pool: "OrderedDict[str, List[Dict]]" = OrderedDict()
        self._thumb_cache: "OrderedDict[str, str]" = OrderedDict()
        self._color_cache: "OrderedDict[str, str]" = OrderedDict()
        self._verified_mp4: Dict[str, tuple[int, int]] = {}
        self._video_locks: Dict[str, threading.Lock] = {}
        self._video_locks_guard = threading.Lock()
        self._urgent_queue: "queue.PriorityQueue" = queue.PriorityQueue()
        self._bg_queue: "queue.PriorityQueue" = queue.PriorityQueue()
        self._prep_seq = itertools.count()
        self._prep_pending: Dict[tuple[str, str], tuple[int, int]] = {}
        self._prep_running: set[tuple[str, str]] = set()
        self._prep_events: Dict[tuple[str, str], threading.Event] = {}
        self._prep_guard = threading.Lock()
        self._failed_media: set[tuple[str, str]] = set()
        self._urgent_worker_started = False
        self._bg_worker_started = False

    def _get_video_lock(self, video_id: str) -> threading.Lock:
        with self._video_locks_guard:
            if video_id not in self._video_locks:
                if len(self._video_locks) >= MAX_VIDEO_LOCKS:
                    for k in list(self._video_locks.keys()):
                        if k == video_id:
                            continue
                        if not self._video_locks[k].locked():
                            del self._video_locks[k]
                        if len(self._video_locks) < MAX_VIDEO_LOCKS:
                            break
                self._video_locks[video_id] = threading.Lock()
            return self._video_locks[video_id]

    def _get_prep_event(self, video_id: str, ext: str) -> threading.Event:
        key = (video_id, ext)
        with self._prep_guard:
            ev = self._prep_events.get(key)
            if ev is None:
                ev = threading.Event()
                self._prep_events[key] = ev
            return ev

    def _notify_prep_done(self, video_id: str, ext: str) -> None:
        with self._prep_guard:
            ev = self._prep_events.get((video_id, ext))
            if ev is not None:
                ev.set()

    def public_url_for(self, video_id: str, ext: str = "mp4") -> str:
        base = f"{PUBLIC_URL_BASE}/{video_id}.{ext}"
        return f"{base}?v=24" if ext == "mp4" else base

    def is_media_cached(self, video_id: str, ext: str = "mp4") -> bool:
        path = os.path.join(CACHE_DIR, f"{video_id}.{ext}")
        min_size = 50000 if ext == "mp4" else 10000
        try:
            stat = os.stat(path)
            if stat.st_size <= min_size:
                return False
            if ext == "mp4":
                version = (stat.st_mtime_ns, stat.st_size)
                if self._verified_mp4.get(video_id) != version:
                    if not self._compatible_video(self._probe_video(path)):
                        logger.warning("MP4 en caché incompatible: %s; se regenerará", video_id)
                        return False
                    self._verified_mp4[video_id] = version
            return True
        except FileNotFoundError:
            return False
        except (OSError, ValueError, RuntimeError, subprocess.SubprocessError, json.JSONDecodeError) as exc:
            logger.warning("No se pudo validar caché %s.%s: %s", video_id, ext, exc)
            return False

    def prebuffer_audio(self, video_id: str, priority: int = 0) -> None:
        self._enqueue_media_prep(video_id, media_type="audio", priority=priority)

    def prebuffer_apl_track(self, video_id: str, priority: int = 1) -> None:
        self._enqueue_media_prep(video_id, media_type="apl_mp4", priority=priority)

    prebuffer_video = prebuffer_apl_track

    def wait_for_media(self, video_id: str, ext: str = "mp4", timeout: float = 2.5) -> bool:
        if not video_id:
            return False
        if self.is_media_cached(video_id, ext):
            return True
        if timeout <= 0:
            return False
        ev = self._get_prep_event(video_id, ext)
        if self.is_media_cached(video_id, ext):
            return True
        if self.is_media_failed(video_id, ext):
            return False
        ev.wait(timeout=timeout)
        return self.is_media_cached(video_id, ext)

    def wait_for_audio(self, video_id: str, timeout: float = 2.5) -> bool:
        return self.wait_for_media(video_id, ext="m4a", timeout=timeout)

    def resolve_best_thumbnail(self, video_id: str, initial_url: Optional[str] = None) -> str:
        """Promueve carátulas 4:3 (con franjas negras) a 16:9 HD cuando YouTube las ofrece."""
        if not video_id:
            return normalize_thumbnail_url(initial_url, video_id)
        cached = self._thumb_cache.get(video_id)
        if cached:
            self._thumb_cache.move_to_end(video_id)
            return cached

        normalized = normalize_thumbnail_url(initial_url, video_id)
        lower_path = normalized.split("?")[0].lower()
        if "maxresdefault" in lower_path or "hq720" in lower_path or "googleusercontent.com" in lower_path:
            self._cache_thumb(video_id, normalized)
            return normalized

        for candidate in (
            f"https://i.ytimg.com/vi/{video_id}/maxresdefault.jpg",
            f"https://i.ytimg.com/vi/{video_id}/hq720.jpg",
        ):
            try:
                resp = requests.head(candidate, timeout=1.0, allow_redirects=True)
                content_len = int(resp.headers.get("Content-Length") or 0)
                if resp.status_code == 200 and content_len > 4000:
                    self._cache_thumb(video_id, candidate)
                    return candidate
            except Exception:
                pass

        self._cache_thumb(video_id, normalized)
        return normalized

    def _cache_thumb(self, video_id: str, url: str) -> None:
        self._thumb_cache[video_id] = url
        self._thumb_cache.move_to_end(video_id)
        while len(self._thumb_cache) > MAX_THUMB_CACHE_SIZE:
            self._thumb_cache.popitem(last=False)

    @staticmethod
    def _rgb_to_backdrop_hex(pixels_rgb: bytes) -> str:
        """Calcula un tono dominante oscuro legible sobre texto blanco a partir de bytes RGB24."""
        if not pixels_rgb or len(pixels_rgb) < 3:
            return DEFAULT_BACKDROP_COLOR

        weighted_r = 0.0
        weighted_g = 0.0
        weighted_b = 0.0
        total_weight = 0.0
        max_sat = 0.0

        for i in range(0, len(pixels_rgb) - 2, 3):
            r = pixels_rgb[i] / 255.0
            g = pixels_rgb[i + 1] / 255.0
            b = pixels_rgb[i + 2] / 255.0
            _, l, s = colorsys.rgb_to_hls(r, g, b)
            max_sat = max(max_sat, s)
            # Evita negros o blancos quemados y prioriza áreas con color real de la portada.
            if l < 0.06 or l > 0.94:
                continue
            weight = 0.15 + (s ** 1.5) * 4.0
            weighted_r += r * weight
            weighted_g += g * weight
            weighted_b += b * weight
            total_weight += weight

        if total_weight <= 0 or max_sat < 0.10:
            return "#172030"

        avg_r = weighted_r / total_weight
        avg_g = weighted_g / total_weight
        avg_b = weighted_b / total_weight
        h, l, s = colorsys.rgb_to_hls(avg_r, avg_g, avg_b)
        target_s = min(0.66, max(0.30, s * 0.92))
        target_l = max(0.15, min(0.24, 0.16 + l * 0.09))
        nr, ng, nb = colorsys.hls_to_rgb(h, target_l, target_s)
        return "#{:02X}{:02X}{:02X}".format(
            max(0, min(255, int(round(nr * 255)))),
            max(0, min(255, int(round(ng * 255)))),
            max(0, min(255, int(round(nb * 255)))),
        )

    def extract_backdrop_color(self, video_id: str, thumbnail_url: Optional[str] = None) -> str:
        """Extrae y cachea un color oscuro armónico de la carátula usando FFmpeg 16x16."""
        if not video_id:
            return DEFAULT_BACKDROP_COLOR
        cached = self._color_cache.get(video_id)
        if cached:
            self._color_cache.move_to_end(video_id)
            return cached

        candidates = []
        if thumbnail_url and isinstance(thumbnail_url, str) and thumbnail_url.startswith("https://"):
            candidates.append(f"https://i.ytimg.com/vi/{video_id}/mqdefault.jpg" if "i.ytimg.com/" in thumbnail_url else thumbnail_url)
        else:
            candidates.append(f"https://i.ytimg.com/vi/{video_id}/mqdefault.jpg")

        color_hex = DEFAULT_BACKDROP_COLOR
        get_fn = getattr(requests, "get", None)
        if callable(get_fn):
            for url in candidates:
                try:
                    resp = get_fn(url, timeout=1.2)
                    content = getattr(resp, "content", None)
                    if getattr(resp, "status_code", 0) == 200 and isinstance(content, (bytes, bytearray)) and len(content) > 512:
                        proc = subprocess.run(
                            [
                                "ffmpeg", "-y", "-v", "error",
                                "-i", "pipe:0",
                                "-vf", "scale=16:16:flags=area",
                                "-f", "rawvideo", "-pix_fmt", "rgb24", "pipe:1",
                            ],
                            input=bytes(content),
                            capture_output=True,
                            timeout=2.5,
                            check=True,
                        )
                        color_hex = self._rgb_to_backdrop_hex(proc.stdout)
                        break
                except Exception:
                    pass

        self._color_cache[video_id] = color_hex
        self._color_cache.move_to_end(video_id)
        while len(self._color_cache) > MAX_THUMB_CACHE_SIZE:
            self._color_cache.popitem(last=False)
        return color_hex

    def search_video(self, raw_query: str, mode: str = "audio") -> Optional[Dict]:
        """Limpia la consulta de voz y obtiene el mejor candidato con ytsearch5."""
        cleaned_query = clean_voice_query(raw_query)
        search_target = build_search_query(cleaned_query, mode=mode)

        logger.info("Búsqueda YouTube: raw='%s' -> cleaned='%s' -> target='%s'",
                    raw_query, cleaned_query, search_target)

        opts = {
            **self.ydl_opts_base,
            "extract_flat": True,
        }

        try:
            with yt_dlp.YoutubeDL(opts) as ydl:
                res = ydl.extract_info(f"ytsearch5:{search_target}", download=False)
                if res and "entries" in res:
                    candidate = rank_search_candidates(res["entries"], cleaned_query, mode=mode)
                    if candidate:
                        return candidate
        except Exception as e:
            logger.warning("Error en búsqueda '%s': %s", search_target, e)

        if search_target != cleaned_query:
            try:
                with yt_dlp.YoutubeDL(opts) as ydl:
                    res = ydl.extract_info(f"ytsearch5:{cleaned_query}", download=False)
                    if res and "entries" in res:
                        candidate = rank_search_candidates(res["entries"], cleaned_query, mode=mode)
                        if candidate:
                            return candidate
            except Exception as e:
                logger.error("Error en búsqueda fallback '%s': %s", cleaned_query, e, exc_info=True)

        return None

    search_track = search_video

    @staticmethod
    def _probe_audio(path: str) -> dict:
        cmd = [
            "ffprobe", "-v", "error", "-show_entries",
            "stream=codec_name,codec_type,channels,sample_rate:format=format_name",
            "-of", "json", path
        ]
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=15, check=True)
        data = json.loads(result.stdout)
        streams = data.get("streams") or []
        audio = next((s for s in streams if s.get("codec_type") == "audio"), None)
        if not audio:
            raise ValueError(f"Stream de audio ausente en {os.path.basename(path)}")
        return {"audio": audio, "format": data.get("format") or {}}

    @staticmethod
    def _probe_video(path: str) -> dict:
        cmd = [
            "ffprobe", "-v", "error", "-show_entries",
            "stream=codec_name,codec_type,width,height,pix_fmt,display_aspect_ratio,"
            "color_space,color_primaries,r_frame_rate:format=format_name",
            "-of", "json", path
        ]
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=15, check=True)
        data = json.loads(result.stdout)
        streams = data.get("streams") or []
        video = next((s for s in streams if s.get("codec_type") == "video"), None)
        audio = next((s for s in streams if s.get("codec_type") == "audio"), None)
        if not video or not audio:
            raise ValueError(f"Video o audio ausente en {os.path.basename(path)}")
        return {"video": video, "audio": audio, "format": data.get("format") or {}}

    @staticmethod
    def _parse_fps(rate_str: Optional[str]) -> Optional[float]:
        if not rate_str or not isinstance(rate_str, str):
            return None
        try:
            if "/" in rate_str:
                num_s, den_s = rate_str.split("/", 1)
                den = float(den_s)
                return float(num_s) / den if den > 0 else None
            return float(rate_str)
        except (TypeError, ValueError, ZeroDivisionError):
            return None

    @classmethod
    def _compatible_video(cls, probe: dict) -> bool:
        v = probe["video"]
        a = probe["audio"]
        width, height = int(v.get("width") or 0), int(v.get("height") or 0)
        if not (0 < width <= 1280 and 0 < height <= 720):
            return False
        ratio = width / height
        if abs(ratio - 16 / 9) > 0.05 and v.get("display_aspect_ratio") != "16:9":
            return False
        fps = cls._parse_fps(v.get("r_frame_rate"))
        if fps is not None and fps < 12.0:
            return False
        container = (probe.get("format") or {}).get("format_name")
        if container and "mp4" not in container.split(",") and "mov" not in container.split(","):
            return False
        return (
            v.get("codec_name") == "h264"
            and v.get("pix_fmt") == "yuv420p"
            and a.get("codec_name") == "aac"
            and v.get("color_space") in (None, "unknown", "bt709")
            and v.get("color_primaries") in (None, "unknown", "bt709")
        )

    def _normalize_audio_if_needed(self, input_path: str, output_path: str) -> None:
        probe = self._probe_audio(input_path)
        audio_codec = (probe["audio"].get("codec_name") or "").lower()
        container = (probe["format"].get("format_name") or "").lower()
        container_parts = {part.strip() for part in container.split(",") if part.strip()}
        already_m4a_aac = audio_codec == "aac" and bool(container_parts & {"mp4", "mov", "m4a"})

        cmd = ["ffmpeg", "-y", "-v", "error", "-i", input_path, "-vn"]
        if already_m4a_aac:
            cmd += ["-c:a", "copy"]
        else:
            cmd += ["-c:a", "aac", "-b:a", "128k"]
        cmd += ["-movflags", "+faststart", "-f", "mp4", output_path]

        try:
            subprocess.run(cmd, check=True, capture_output=True, timeout=180)
            if not os.path.exists(output_path) or os.path.getsize(output_path) < 10000:
                raise RuntimeError("FFmpeg no generó un M4A válido")
        except Exception:
            if os.path.exists(output_path):
                os.remove(output_path)
            raise

    def prepare_audio(self, video_id: str) -> str:
        """Descarga únicamente el audio AAC/M4A de forma atómica."""
        target_file = os.path.join(CACHE_DIR, f"{video_id}.m4a")
        public_url = self.public_url_for(video_id, "m4a")

        if self.is_media_cached(video_id, "m4a"):
            touch_file(target_file)
            return public_url

        lock = self._get_video_lock(video_id)
        with lock:
            if self.is_media_cached(video_id, "m4a"):
                touch_file(target_file)
                return public_url

            video_url = f"https://www.youtube.com/watch?v={video_id}"
            raw_prefix = f"raw_{video_id}."
            opts = {
                **self.ydl_opts_base,
                "format": "bestaudio[ext=m4a]/bestaudio/best",
                "outtmpl": os.path.join(CACHE_DIR, f"raw_{video_id}.%(ext)s"),
            }

            logger.info("Descargando y preparando audio %s...", video_id)
            raw_file = None
            ready_file = os.path.join(CACHE_DIR, f"temp_{video_id}.m4a")
            try:
                try:
                    with yt_dlp.YoutubeDL(opts) as ydl:
                        ydl.download([video_url])
                except Exception as e:
                    logger.info("Extracción default falló para %s (%s); reintentando con mweb/android.", video_id, e)
                    opts_fallback = dict(opts)
                    opts_fallback["extractor_args"] = {
                        **self.ydl_opts_base["extractor_args"],
                        "youtube": {"player_client": ["mweb", "android"]}
                    }
                    with yt_dlp.YoutubeDL(opts_fallback) as ydl:
                        ydl.download([video_url])

                candidates = [
                    os.path.join(CACHE_DIR, f) for f in os.listdir(CACHE_DIR)
                    if f.startswith(raw_prefix)
                    and not f.endswith((".part", ".ytdl", ".tmp", ".json"))
                ]
                raw_file = next((p for p in candidates if os.path.isfile(p)), None)
                if not raw_file or os.path.getsize(raw_file) < 10000:
                    raise RuntimeError(f"Archivo de audio ausente o incompleto: {video_id}")

                self._normalize_audio_if_needed(raw_file, ready_file)
                os.replace(ready_file, target_file)
                touch_file(target_file)
                schedule_cache_prune()
                logger.info("Audio %s validado M4A/AAC faststart y publicado.", video_id)
                return public_url
            finally:
                if os.path.isfile(ready_file):
                    try:
                        os.remove(ready_file)
                    except OSError:
                        pass
                if raw_file and os.path.isfile(raw_file):
                    try:
                        os.remove(raw_file)
                    except OSError:
                        pass

    def _ensure_black_24fps_template(self) -> str:
        """Crea una única vez una plantilla H.264 24 fps CFR 320x180 para remux instantáneo (-c:v copy)."""
        tpl_path = BLACK_24FPS_TEMPLATE_PATH
        if os.path.isfile(tpl_path) and os.path.getsize(tpl_path) > 1024:
            return tpl_path

        lock = self._get_video_lock("_tpl_black_24fps")
        with lock:
            if os.path.isfile(tpl_path) and os.path.getsize(tpl_path) > 1024:
                return tpl_path

            tmp_tpl = f"{tpl_path}.tmp.mp4"
            cmd = [
                "ffmpeg", "-y", "-v", "error",
                "-f", "lavfi", "-i", "color=c=black:s=320x180:r=24:d=2",
                "-c:v", "libx264", "-preset", "ultrafast", "-tune", "stillimage",
                "-profile:v", "baseline", "-level", "3.0", "-crf", "36",
                "-g", "24", "-keyint_min", "24", "-sc_threshold", "0", "-pix_fmt", "yuv420p",
                "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709",
                "-an", tmp_tpl,
            ]
            try:
                subprocess.run(cmd, check=True, capture_output=True, timeout=60)
                if not os.path.isfile(tmp_tpl) or os.path.getsize(tmp_tpl) <= 1024:
                    raise RuntimeError("No se pudo crear la plantilla H.264 24fps")
                os.replace(tmp_tpl, tpl_path)
                return tpl_path
            finally:
                if os.path.isfile(tmp_tpl):
                    try:
                        os.remove(tmp_tpl)
                    except OSError:
                        pass

    def prepare_apl_track(self, video_id: str) -> str:
        """Empaqueta el audio M4A con pista H.264 24 fps CFR estándar por remux rápido."""
        target_mp4 = os.path.join(CACHE_DIR, f"{video_id}.mp4")
        public_url = self.public_url_for(video_id, "mp4")

        if self.is_media_cached(video_id, "mp4"):
            touch_file(target_mp4)
            return public_url

        m4a_path = os.path.join(CACHE_DIR, f"{video_id}.m4a")
        if not self.is_media_cached(video_id, "m4a"):
            self.prepare_audio(video_id)

        lock = self._get_video_lock(f"{video_id}_mp4")
        with lock:
            if self.is_media_cached(video_id, "mp4"):
                touch_file(target_mp4)
                return public_url

            tpl_path = self._ensure_black_24fps_template()
            temp_mp4 = os.path.join(CACHE_DIR, f"temp_{video_id}.mp4")
            cmd = [
                "ffmpeg", "-y", "-v", "error",
                "-stream_loop", "-1", "-i", tpl_path,
                "-i", m4a_path,
                "-map", "0:v:0", "-map", "1:a:0",
                "-c:v", "copy", "-c:a", "copy",
                "-shortest", "-movflags", "+faststart", "-f", "mp4",
                temp_mp4,
            ]
            try:
                subprocess.run(cmd, check=True, capture_output=True, timeout=120)
                if not os.path.exists(temp_mp4) or os.path.getsize(temp_mp4) < 50000:
                    raise RuntimeError("FFmpeg no generó un MP4 24fps válido")
                os.replace(temp_mp4, target_mp4)
                touch_file(target_mp4)
                schedule_cache_prune()
                logger.info("MP4 24fps listo para APL: %s", video_id)
                return public_url
            finally:
                if os.path.isfile(temp_mp4):
                    try:
                        os.remove(temp_mp4)
                    except OSError:
                        pass

    prepare_video = prepare_apl_track

    def is_media_failed(self, video_id: str, ext: Optional[str] = None) -> bool:
        with self._prep_guard:
            if ext:
                return (video_id, ext) in self._failed_media
            return any(vid == video_id for vid, _ in self._failed_media)

    def _enqueue_media_prep(self, video_id: str, media_type: str, priority: int) -> None:
        if not video_id:
            return
        ext = "m4a" if media_type == "audio" else "mp4"
        if self.is_media_cached(video_id, ext):
            with self._prep_guard:
                self._failed_media.discard((video_id, ext))
            self._notify_prep_done(video_id, ext)
            return

        key = (video_id, media_type)
        with self._prep_guard:
            self._failed_media.discard((video_id, ext))
            ev = self._prep_events.get((video_id, ext))
            if ev is None:
                ev = threading.Event()
                self._prep_events[(video_id, ext)] = ev
            else:
                ev.clear()

            if priority == 0:
                for pending_key, (pending_priority, _) in list(self._prep_pending.items()):
                    if pending_priority == 0 and pending_key != key:
                        del self._prep_pending[pending_key]

            if key in self._prep_running:
                return

            pending = self._prep_pending.get(key)
            if pending is not None and pending[0] <= priority:
                return

            if priority == 0:
                if not self._urgent_worker_started:
                    threading.Thread(
                        target=self._prep_worker_loop,
                        args=(self._urgent_queue,),
                        daemon=True,
                        name="UrgentMediaWorker",
                    ).start()
                    self._urgent_worker_started = True
                target_q = self._urgent_queue
            else:
                if not self._bg_worker_started:
                    threading.Thread(
                        target=self._prep_worker_loop,
                        args=(self._bg_queue,),
                        daemon=True,
                        name="PrebufferMediaWorker",
                    ).start()
                    self._bg_worker_started = True
                target_q = self._bg_queue

            seq = next(self._prep_seq)
            self._prep_pending[key] = (priority, seq)
            target_q.put((priority, seq, video_id, media_type))

    def _prep_worker_loop(self, work_queue: "queue.PriorityQueue") -> None:
        while True:
            priority, seq, video_id, media_type = work_queue.get()
            key = (video_id, media_type)
            ext = "m4a" if media_type == "audio" else "mp4"
            try:
                with self._prep_guard:
                    if self._prep_pending.get(key) != (priority, seq):
                        continue
                    del self._prep_pending[key]
                    self._prep_running.add(key)

                try:
                    if media_type == "audio":
                        self.prepare_audio(video_id)
                    else:
                        self.prepare_apl_track(video_id)
                    with self._prep_guard:
                        self._failed_media.discard((video_id, ext))
                except Exception as e:
                    with self._prep_guard:
                        self._failed_media.add((video_id, ext))
                    logger.warning("Aviso en preparación de %s (%s): %s", video_id, media_type, e)
                finally:
                    with self._prep_guard:
                        self._prep_running.discard(key)
                        if len(self._prep_events) > MAX_VIDEO_LOCKS:
                            for k in list(self._prep_events.keys()):
                                if k != (video_id, ext) and self._prep_events[k].is_set():
                                    del self._prep_events[k]
                                if len(self._prep_events) <= MAX_VIDEO_LOCKS // 2:
                                    break
                    self._notify_prep_done(video_id, ext)
            finally:
                work_queue.task_done()

    @staticmethod
    def _extract_artist_hint(title: str, channel: str) -> str:
        artist = ""
        if " - " in title:
            artist = title.split(" - ")[0].strip()
        elif "–" in title:
            artist = title.split("–")[0].strip()
        elif "," in title:
            parts = [p.strip() for p in title.split(",") if p.strip()]
            if len(parts) >= 2:
                artist = parts[1].split("-")[0].strip()
        elif channel and not channel.lower().endswith("vevo") and not channel.lower().endswith("topic"):
            artist = channel.strip()
        else:
            words = title.split()
            artist = " ".join(words[:2]) if len(words) >= 2 else title
        artist = re.sub(r"[\[\]\(\)\|\.,]", "", artist).strip()
        return artist or title

    def _parse_flat_entries(self, entries: list) -> List[Dict]:
        parsed = []
        seen_ids = set()
        for entry in entries or []:
            if not isinstance(entry, dict):
                continue
            eid = entry.get("id")
            if not eid or len(eid) != 11 or eid.startswith("UC") or eid in seen_ids:
                continue
            if entry.get("is_live") or entry.get("live_status") == "is_live":
                continue
            duration = entry.get("duration")
            if duration and isinstance(duration, (int, float)) and (duration < 35 or duration > 1200):
                continue

            etitle = entry.get("title") or "Música"
            echannel = entry.get("channel") or entry.get("uploader") or "YouTube"
            ethumb = pick_best_thumbnail(entry, eid)
            parsed.append({
                "id": eid,
                "title": clean_display_title(etitle),
                "channel": echannel,
                "thumbnail": ethumb,
                "duration": duration,
            })
            seen_ids.add(eid)
        return parsed

    def _fetch_rd_mix(self, video_id: str) -> List[Dict]:
        if video_id in self._rd_mix_pool:
            self._rd_mix_pool.move_to_end(video_id)
            return self._rd_mix_pool[video_id]

        mix_url = f"https://www.youtube.com/watch?v={video_id}&list=RD{video_id}&start_radio=1"
        opts = {
            **self.ydl_opts_base,
            "extract_flat": "in_playlist",
            "playlistend": 25,
            "ignoreerrors": True,
            "skip_download": True,
        }
        items: List[Dict] = []
        try:
            with yt_dlp.YoutubeDL(opts) as ydl:
                res = ydl.extract_info(mix_url, download=False)
                if res and "entries" in res:
                    items = self._parse_flat_entries(res["entries"])
        except Exception as e:
            logger.warning("RD Mix falló para %s (%s); se usará fallback.", video_id, e)

        if items:
            self._rd_mix_pool[video_id] = items
            self._rd_mix_pool.move_to_end(video_id)
            while len(self._rd_mix_pool) > MAX_POOL_SIZE:
                self._rd_mix_pool.popitem(last=False)
        return items

    def _fetch_artist_fallback(self, artist: str) -> List[Dict]:
        artist_key = artist.lower().strip()
        if artist_key in self._artist_suggestion_pool:
            self._artist_suggestion_pool.move_to_end(artist_key)
            return self._artist_suggestion_pool[artist_key]

        opts = {**self.ydl_opts_base, "extract_flat": True}
        combined: List[Dict] = []
        seen_ids = set()
        for q in (f"ytsearch8:{artist}", f"ytsearch8:{artist} mix"):
            try:
                with yt_dlp.YoutubeDL(opts) as ydl:
                    res = ydl.extract_info(q, download=False)
                    for item in self._parse_flat_entries((res or {}).get("entries") or []):
                        if item["id"] not in seen_ids:
                            combined.append(item)
                            seen_ids.add(item["id"])
            except Exception as e:
                logger.warning("Fallback '%s' falló: %s", q, e)

        if combined:
            self._artist_suggestion_pool[artist_key] = combined
            self._artist_suggestion_pool.move_to_end(artist_key)
            while len(self._artist_suggestion_pool) > MAX_POOL_SIZE:
                self._artist_suggestion_pool.popitem(last=False)
        return combined

    def get_related_suggestions(
        self,
        current_video_id: str,
        title: str,
        channel: str = "",
        exclude_ids: Optional[list] = None,
        exclude_titles: Optional[list] = None,
        limit: int = 5,
    ) -> List[Dict]:
        """
        Motor de recomendaciones tipo YouTube original:
        1. Tier 1: Mix/Radio oficial de YouTube (list=RD{video_id}&start_radio=1).
        2. Tier 2: Búsqueda por artista + mix si RD falla o es insuficiente.
        Deduplica por ID y título normalizado, y limita repetición consecutiva del mismo artista.
        """
        exclude = set(exclude_ids or [])
        if current_video_id:
            exclude.add(current_video_id)
        blocked_titles = {normalize_track_title(t) for t in (exclude_titles or []) if t}
        if title:
            blocked_titles.add(normalize_track_title(title))

        pool = list(self._fetch_rd_mix(current_video_id)) if current_video_id else []
        if len(pool) < limit + 2:
            artist = self._extract_artist_hint(title, channel)
            if artist:
                existing = {s["id"] for s in pool}
                for item in self._fetch_artist_fallback(artist):
                    if item["id"] not in existing:
                        pool.append(item)
                        existing.add(item["id"])

        selected: List[Dict] = []
        overflow: List[Dict] = []
        artist_counts: Dict[str, int] = {}

        for item in pool:
            if item["id"] in exclude:
                continue
            norm_t = normalize_track_title(item.get("title") or "")
            if norm_t and norm_t in blocked_titles:
                continue

            artist_norm = self._extract_artist_hint(item.get("title") or "", item.get("channel") or "").lower()
            count = artist_counts.get(artist_norm, 0)
            if count < 2:
                selected.append(dict(item))
                artist_counts[artist_norm] = count + 1
                if norm_t:
                    blocked_titles.add(norm_t)
            else:
                overflow.append(dict(item))

            if len(selected) >= limit:
                break

        if len(selected) < limit:
            for item in overflow:
                norm_t = normalize_track_title(item.get("title") or "")
                if norm_t and norm_t in blocked_titles:
                    continue
                selected.append(item)
                if norm_t:
                    blocked_titles.add(norm_t)
                if len(selected) >= limit:
                    break

        return selected[:limit]
