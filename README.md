# Vortex Player

**Español** | [English](README.en.md)

Custom Skill de Amazon Alexa y backend FastAPI para reproducir música de YouTube en dispositivos Echo con pantalla (**Echo Show / Vega OS** mediante APL) y sin pantalla (**Echo Dot / Pop / Studio** mediante `AudioPlayer`).

![Vortex Player en Echo Show 5](docs/images/echo-show-5-apl.jpg)

---

## Cómo funciona

- **Detección automática de interfaz:**
  - **Echo con pantalla (`ALEXA_PRESENTATION_APL`):** renderiza una interfaz APL `2023.1` con primitivos nativos y gráficos `AVG` (sin `alexa-layouts`). Incluye carátula (`216dp`), fondo dinámico calculado desde la portada (`FFmpeg 16×16`), barra táctil de 20 segmentos (`seekTo`), controles circulares siempre visibles y 3 tarjetas de recomendaciones.
  - **Echo sin pantalla (`AUDIO_PLAYER`):** envía directivas `AudioPlayer.Play` (`REPLACE_ALL` / `ENQUEUE`), metadatos con carátula y soporte de botones físicos/táctiles (`PlaybackController`).
- **Pipeline compatible con Vega OS:** descarga únicamente el stream de audio (`yt-dlp` → `.m4a` AAC `+faststart`) y, para pantallas APL, lo remuxa (`-c:v copy -c:a copy`) junto a una plantilla H.264 negra `320×180` a `24 fps` (`.mp4?v=24`) en un componente `<Video>` de `16dp × 9dp`.
- **Cola y recomendaciones continuas:** genera la siguiente cola desde YouTube Mix (`list=RD{video_id}`) con respaldo por artista, deduplica títulos repetidos y separa las descargas urgentes de las precargas en segundo plano.
- **Estado por dispositivo y caché LRU/TTL:** mantiene colas por `device_id` (hasta 50 pistas, `loop` y `shuffle`) y poda automática en disco por tamaño máximo, cantidad de archivos y antigüedad.
- **Soporte anti-bot:** integra `bgutil-ytdlp-pot-provider`, runtime JS **Deno** y carga opcional de cookies en formato Netscape (`backend/cookies.txt`).

| Con pantalla (`ALEXA_PRESENTATION_APL`) | Sin pantalla (`AUDIO_PLAYER`) |
| :---: | :---: |
| ![Familia Echo Show con Vortex Player](docs/images/echo-show-family-apl.jpg) | ![Altavoces Echo con AudioPlayer](docs/images/echo-speakers-audio.jpg) |
| *Echo Show 5, 8, 10 y 15* | *Echo Studio, Echo Dot y Echo Pop* |

```mermaid
flowchart TD
    User["Usuario (Voz / Táctil)"] --> Echo["Echo Show / Echo Dot"]
    Echo --> Alexa["Amazon Alexa Cloud"]
    Alexa -- "POST /api/alexa" --> Tunnel["Cloudflare Tunnel / Proxy HTTPS"]
    Tunnel --> API["FastAPI (uvicorn --workers 1)"]

    API --> Handlers["skill_handlers.py"]
    Handlers --> State["Cola y estado por dispositivo"]
    Handlers --> Media["yt-dlp + FFmpeg"]
    Media --> POT["pot-provider (PO Token)"]
    Media --> Cache["Caché TTL + LRU (.m4a / .mp4)"]

    Handlers -- "Con pantalla: APL 2023.1" --> Echo
    Handlers -- "Sin pantalla: AudioPlayer" --> Echo
    Echo -- "GET /media/{id}.mp4 o .m4a (HTTP 206)" --> API
```

---

## Estructura del proyecto

```text
VortexPlayerbyAlexa/
├── LICENSE
├── README.md
├── README.en.md
├── CHANGELOG.md
├── CONFIGURACION_ALEXA_DEVELOPER.md
├── .gitignore
├── docs/
│   └── images/
│       ├── echo-show-5-apl.jpg
│       ├── echo-show-family-apl.jpg
│       └── echo-speakers-audio.jpg
├── backend/
│   ├── Dockerfile
│   ├── docker-compose.yml
│   ├── requirements.txt
│   ├── .env.example
│   ├── cookies.txt.example
│   ├── app/
│   │   ├── main.py              # FastAPI: /api/alexa, /media/{filename}, /health, /api/admin/cache*
│   │   ├── skill_handlers.py    # Intents de voz, UserEvent, AudioPlayer y PlaybackController
│   │   ├── apl_templates.py     # Plantillas APL 2023.1 (carga animada y reproductor)
│   │   ├── media_service.py     # Búsqueda yt-dlp, Mix RD, audio .m4a, remux MP4 24fps y color
│   │   ├── playback_state.py    # Cola de reproducción, shuffle/loop y estado APL por device_id
│   │   ├── query_optimizer.py   # Limpieza de consultas de voz, deduplicación y ranking
│   │   └── cache_manager.py     # Limpieza de temporales y poda TTL + LRU
│   ├── config/
│   │   └── nginx.conf           # Plantilla alternativa para proxy inverso Nginx
│   └── tests/                   # Suite unitaria con stdlib unittest
└── skill-package/
    ├── skill.json               # Manifiesto de la skill (APL + Audio Player)
    └── interactionModels/
        └── custom/
            └── es-ES.json       # Modelo de interacción en español
```

---

## Despliegue con Docker Compose

### 1. Configuración inicial

```bash
git clone https://github.com/AngeloBarzolaVillamar/VortexPlayerbyAlexa.git
cd VortexPlayerbyAlexa/backend

cp .env.example .env
cp cookies.txt.example cookies.txt
```

Variables principales en `backend/.env`:
- `MEDIA_PUBLIC_URL`: URL HTTPS pública hacia `/media` (ej. `https://alexa.tu-dominio.com/media`).
- `CLOUDFLARE_TUNNEL_TOKEN`: token del túnel apuntando a `http://alexa-backend:8000`.
- `VERIFY_ALEXA_SIGNATURE`: `false` en pruebas locales/simulador; `true` en entorno público.
- `ADMIN_API_KEY`: clave para autenticar `/api/admin/cache*` mediante cabecera `X-Admin-Key`.

Si YouTube bloquea extracciones desde tu IP, coloca cookies exportadas en formato Netscape dentro de `backend/cookies.txt`. Si el archivo solo contiene comentarios de ejemplo, se omite y opera solo con `pot-provider`.

### 2. Arranque

```bash
cd backend
docker compose up -d --build
curl -s http://localhost:8010/health
```

`docker-compose.yml` levanta tres servicios:
- `alexa-backend` (FastAPI en puerto `8010:8000` con `--workers 1`, necesario porque las colas y el estado viven en memoria).
- `pot-provider` (`brainicism/bgutil-ytdlp-pot-provider` en `http://pot-provider:4416`, sin puerto expuesto al host).
- `cloudflared` (túnel Cloudflare Zero Trust, dependiente del healthcheck del backend).

### Uso con Nginx (opcional)

Si expones el backend con Nginx en lugar de `cloudflared`, parte de [`backend/config/nginx.conf`](backend/config/nginx.conf) teniendo en cuenta:
1. Ajustar `proxy_pass` a `http://127.0.0.1:8010` si Nginx corre en el host junto al `docker-compose.yml` actual.
2. Enrutar también `/media/` vía `proxy_pass` a FastAPI (en lugar de `alias`) si quieres conservar la espera automática (`MEDIA_WAIT_TIMEOUT`), las cabeceras `Cache-Control: no-store` en `4xx` y la actualización de acceso LRU.

---

## Variables de entorno

| Variable | Por defecto | Descripción |
| :--- | :--- | :--- |
| `MEDIA_CACHE_DIR` | `backend/cache` *(Docker: `/var/media/cache`)* | Directorio de archivos `.m4a` y `.mp4`. |
| `MEDIA_PUBLIC_URL` | `http://localhost:8000/media` | URL base HTTPS pública para descargas desde Alexa. |
| `COOKIES_FILE` | `backend/cookies.txt` *(Docker: `/etc/alexa-media/cookies.txt`)* | Archivo Netscape de cookies de YouTube. |
| `POT_PROVIDER_URL` | `http://127.0.0.1:4416` *(Compose: `http://pot-provider:4416`)* | Endpoint interno de `bgutil-ytdlp-pot-provider`. |
| `VERIFY_ALEXA_SIGNATURE` | `false` | Verifica firma criptográfica y certificado de peticiones Alexa (`true` en producción). |
| `MEDIA_CACHE_MAX_GB` | `3.0` | Límite de almacenamiento antes de ejecutar poda LRU. |
| `MEDIA_CACHE_MAX_FILES` | `50` | Máximo de archivos retenidos en caché. |
| `MEDIA_CACHE_MAX_AGE_HOURS` | `48` | Tiempo máximo de retención por archivo (TTL). |
| `AUDIO_PREWAIT_SECONDS` | `2.5` | Espera breve en el turno de voz antes de responder `AudioPlayer.Play`. |
| `MEDIA_WAIT_TIMEOUT` | `15` | Espera máxima en `GET /media/{filename}` mientras termina la preparación. |
| `MEDIA_PREP_TIMEOUT` | `120` | Límite de espera de la pantalla de carga APL (`checkVideoReady`). |
| `ADMIN_API_KEY` | *(vacío)* | Clave para cabecera `X-Admin-Key` en `/api/admin/cache*` (si está vacía, no exige autenticación). |
| `CLOUDFLARE_TUNNEL_TOKEN` | — | Token usado por el servicio `cloudflared` en Compose. |

---

## Endpoints HTTP

| Método | Ruta | Descripción |
| :--- | :--- | :--- |
| `GET`, `HEAD` | `/` | Estado básico del servicio. |
| `GET`, `HEAD` | `/api/alexa` | Verificación rápida de disponibilidad del endpoint. |
| `POST` | `/api/alexa` | Webhook principal de Amazon Alexa. |
| `GET`, `HEAD` | `/media/{filename}` | Streaming de `.m4a` y `.mp4` con `Accept-Ranges: bytes` (HTTP 206) y `Cache-Control: no-store` en `>= 400`. |
| `GET`, `HEAD` | `/health` | Estado del servidor, motor activo y estadísticas de caché. |
| `GET` | `/api/admin/cache` | Métricas actuales de la caché. |
| `POST` | `/api/admin/cache/clean` | Ejecuta poda manual de caché al 50%. |

---

## Configuración en Alexa Developer Console

La guía paso a paso está en [CONFIGURACION_ALEXA_DEVELOPER.md](CONFIGURACION_ALEXA_DEVELOPER.md). El paquete de la skill se encuentra en [`skill-package/`](skill-package/skill.json) con invocación por defecto `vortex player`.

Ejemplos de comandos en español:
- *"Alexa, abre vortex player"*
- *"Alexa, pon Coldplay en vortex player"*
- *"Alexa, qué sigue"* / *"pon la 2"*
- *"Alexa, siguiente"*, *"anterior"*, *"repite"*, *"pausa"*, *"continúa"*, *"modo aleatorio"*, *"repetir canción"*

---

## Pruebas

La suite corre con `unittest` estándar de Python sin instalar dependencias adicionales:

```bash
cd backend
python -m unittest discover -s tests -v
```

---

## Licencia

[MIT](LICENSE) — ver historial en [CHANGELOG.md](CHANGELOG.md).
