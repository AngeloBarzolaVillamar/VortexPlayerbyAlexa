# Changelog

## [2.0.0] - 2026-12-20

- Reproductor en modo dual automático (`ALEXA_PRESENTATION_APL` para Echo con pantalla y `AUDIO_PLAYER` para Echo sin pantalla).
- Interfaz APL `2023.1` con primitivos nativos y gráficos `AVG` (carátula, gradiente de fondo dinámico, barra de 20 segmentos con `seekTo`, controles siempre visibles y 3 tarjetas de recomendaciones).
- Pipeline audio-first (`yt-dlp` → `.m4a`) con remux a plantilla H.264 negra `320×180` a `24 fps` (`.mp4?v=24`) y puente de desmonte de `500 ms` para compatibilidad con Vega OS.
- Colas por `device_id` (`PlaybackStateManager`), recomendaciones YouTube Mix (`list=RD`), colas de preparación separadas (urgente vs precarga) y caché LRU/TTL.
- Endpoints FastAPI (`/api/alexa`, `/media/{filename}`, `/health`, `/api/admin/cache*`), soporte `bgutil-ytdlp-pot-provider`, Docker Compose y suite de 28 pruebas unitarias (`unittest`).
