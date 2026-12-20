import logging
import re
from typing import Any, Dict, List, Optional

logger = logging.getLogger("query_optimizer")


def clean_voice_query(query: str) -> str:
    """
    Normaliza y limpia el texto capturado por Alexa eliminando coletillas,
    verbos de invocación ('pon', 'reproduce') y frases de relleno ('la canción de', 'por favor').
    """
    if not query:
        return ""

    q = query.strip()
    q = re.sub(r"^[\s\.,¿\?¡\!\"\'\(\)\[\]]+|[\s\.,¿\?¡\!\"\'\(\)\[\]]+$", "", q)

    prefix_patterns = [
        r"^(?:(?:pide|dile)\s+a\s+vortex\s+player\s+que|abre\s+vortex\s+player\s+y|(?:en|de)\s+vortex\s+player|vortex\s+player|abre\s+vortex\s+player)\s+",
        r"^(?:por\s+favor\s+)?(?:reproduce|reproduzca|reproducir|reprodúceme|ponme|ponga|pon|busca|buscar|quiero\s+escuchar|quiero\s+oír|quiero\s+poner|quiero\s+ver|quiero|puedes\s+poner|coloca|toca|escuchar|escucha|play)\s+",
        r"^(?:el\s+videoclip|videoclip|el\s+video|un\s+video|los\s+videos|video\s+oficial|video|videos)(?:\s+de)?\s+",
        r"^(?:la\s+canción|las\s+canciones|canción|canciones|cancion|cancions|la\s+cancion)(?:\s+de)?\s+",
        r"^(?:la\s+música|la\s+musica|música|musica|el\s+audio)(?:\s+de)?\s+",
        r"^(?:el\s+tema|los\s+temas|tema|temas|la\s+rola|las\s+rolas|rola|rolas|la\s+pista)(?:\s+de)?\s+",
        r"^(?:lo\s+más\s+nuevo|lo\s+mas\s+nuevo|lo\s+nuevo|lo\s+mejor|éxitos|exitos|grandes\s+éxitos)(?:\s+de)?\s+",
        r"^(?:el\s+de|la\s+de|los\s+de|las\s+de|algo\s+de|algo\s+bueno\s+de)\s+",
        r"^(?:a)\s+(?=[a-zA-Z0-9áéíóúÁÉÍÓÚ])",
    ]

    changed = True
    while changed:
        changed = False
        for pattern in prefix_patterns:
            new_q = re.sub(pattern, "", q, flags=re.IGNORECASE).strip()
            if new_q and new_q != q:
                q = new_q
                changed = True

    suffix_patterns = [
        r"\s+(?:por\s+favor|gracias|please|pls)$",
        r"\s+(?:en\s+youtube|de\s+youtube)$",
        r"\s+(?:en|de)\s+vortex\s+player$",
        r"\s+(?:ahora|ya)$",
    ]
    for pattern in suffix_patterns:
        q = re.sub(pattern, "", q, flags=re.IGNORECASE).strip()

    q = re.sub(r"\s+", " ", q).strip()
    return q if q else query.strip()


def normalize_track_title(title: str) -> str:
    """Normaliza títulos para deduplicar distintas subidas de la misma canción."""
    if not title:
        return ""
    cleaned = re.sub(r"\([^)]*\)|\[[^\]]*\]", " ", title.lower())
    cleaned = re.sub(
        r"\b(official|oficial|video|audio|lyric|lyrics|letra|hd|4k|en vivo|live|visualizer)\b",
        " ",
        cleaned,
    )
    cleaned = re.sub(r"[^\w\s]", " ", cleaned)
    return re.sub(r"\s+", " ", cleaned).strip()


def clean_display_title(title: str, max_len: int = 80) -> str:
    """Limpia etiquetas entre paréntesis/corchetes sin recortar en exceso."""
    if not title:
        return "Música"
    clean_t = title.split("|")[0].strip()
    clean_t = re.sub(
        r"\s*[\(\[](?:official|oficial|video\s+oficial|music\s+video|audio\s+oficial|lyric\s*video|lyrics|letra|visualizer)[^\)\]]*[\)\]]",
        "",
        clean_t,
        flags=re.IGNORECASE,
    ).strip() or title.strip()
    return clean_t if len(clean_t) <= max_len else clean_t[: max_len - 3] + "..."


def normalize_thumbnail_url(url: Optional[str], video_id: str) -> str:
    """Garantiza una URL HTTPS JPEG/PNG limpia y cacheable (sin WebP ni query params pesados)."""
    fallback = f"https://i.ytimg.com/vi/{video_id}/hqdefault.jpg"
    if not url or not isinstance(url, str):
        return fallback
    cleaned = url.strip()
    if cleaned.startswith("http://"):
        cleaned = "https://" + cleaned[len("http://"):]
    if not cleaned.startswith("https://"):
        return fallback
    lower_path = cleaned.split("?", 1)[0].lower()
    if lower_path.endswith(".webp") or "/vi_webp/" in lower_path:
        return fallback
    if "i.ytimg.com/" in lower_path:
        return cleaned.split("?", 1)[0]
    return cleaned


def pick_best_thumbnail(entry: Optional[Dict[str, Any]], video_id: str) -> str:
    """Selecciona la mejor carátula HTTPS JPEG/PNG evitando franjas negras cuando existe 16:9 HD o 1:1."""
    if isinstance(entry, dict):
        thumbnails = entry.get("thumbnails")
        if isinstance(thumbnails, list) and thumbnails:
            best_url = None
            best_score = -1
            for thumb in thumbnails:
                if not isinstance(thumb, dict):
                    continue
                raw_url = thumb.get("url")
                if not raw_url or not isinstance(raw_url, str):
                    continue
                url = raw_url.strip()
                if url.startswith("http://"):
                    url = "https://" + url[len("http://"):]
                if not url.startswith("https://"):
                    continue
                lower_path = url.split("?")[0].lower()
                if lower_path.endswith(".webp") or "/vi_webp/" in lower_path:
                    continue

                w = int(thumb.get("width") or 0)
                h = int(thumb.get("height") or 0)
                score = min(w, 1280)
                if w >= 500 and h > 0 and w == h:
                    score += 2000  # Carátula cuadrada (YouTube Music)
                elif w >= 720 and h > 0 and abs((w / h) - (16 / 9)) < 0.2:
                    score += 1200  # 16:9 HD sin barras negras
                elif "hq720" in lower_path or "maxresdefault" in lower_path:
                    score += 1000
                elif "sddefault" in lower_path or "hqdefault" in lower_path:
                    score -= 200  # 4:3 suele traer barras negras arriba/abajo

                if score > best_score:
                    best_score = score
                    best_url = url

            if best_url:
                return best_url

        if entry.get("thumbnail"):
            return normalize_thumbnail_url(entry.get("thumbnail"), video_id)

    return f"https://i.ytimg.com/vi/{video_id}/hqdefault.jpg"


def build_search_query(cleaned_query: str, mode: str = "audio") -> str:
    """Retorna la consulta limpia directa para que YouTube use su relevancia natural."""
    return cleaned_query


def rank_search_candidates(candidates: List[Dict[str, Any]], cleaned_query: str, mode: str = "audio") -> Optional[Dict[str, Any]]:
    """
    Filtra candidatos de YouTube descartando canales, directos y Shorts,
    seleccionando el mejor resultado según el orden natural de YouTube.
    """
    if not candidates:
        return None

    query_lower = cleaned_query.lower()
    query_words = [w for w in re.findall(r"\w+", query_lower) if len(w) > 2]

    allows_long = any(w in query_lower for w in [
        "mix", "playlist", "album", "disco", "concierto", "completo",
        "set", "podcast", "hora", "horas"
    ])

    valid_candidates = []

    for idx, c in enumerate(candidates):
        if not c or not isinstance(c, dict):
            continue

        video_id = c.get("id")
        if not video_id or len(video_id) != 11 or video_id.startswith("UC"):
            continue

        if c.get("is_live") or c.get("live_status") == "is_live":
            continue

        title = (c.get("title") or "").lower()
        channel = (c.get("channel") or c.get("uploader") or "").lower()
        duration = c.get("duration")

        if duration and isinstance(duration, (int, float)) and duration < 35:
            continue

        if duration and isinstance(duration, (int, float)) and duration > 1200 and not allows_long:
            continue

        score = max(0, (len(candidates) - idx) * 20)
        matched_words = sum(1 for w in query_words if w in title or w in channel)
        score += (matched_words * 25)

        valid_candidates.append({
            "id": video_id,
            "title": clean_display_title(c.get("title", "Música")),
            "channel": c.get("channel") or c.get("uploader") or "YouTube",
            "thumbnail": pick_best_thumbnail(c, video_id),
            "duration": duration,
            "_score": score,
        })

    if not valid_candidates:
        return None

    valid_candidates.sort(key=lambda x: x["_score"], reverse=True)
    best_candidate = valid_candidates[0]
    # No contaminar la cola inicial con versiones duplicadas de la misma búsqueda;
    # las recomendaciones reales llegan desde YouTube Mix (list=RD).
    best_candidate["suggestions"] = []

    logger.info(
        "Candidato seleccionado: '%s' | Canal: '%s' | Score: %s",
        best_candidate["title"], best_candidate["channel"], best_candidate["_score"]
    )
    return best_candidate
