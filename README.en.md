# Vortex Player

**English** | [Español](README.md)

Self-hosted Amazon Alexa Custom Skill and FastAPI backend for YouTube music playback on screen-equipped Echo devices (**Echo Show / Vega OS** via APL) and screenless Echo speakers (**Echo Dot / Pop / Studio** via `AudioPlayer`).

![Vortex Player on Echo Show 5](docs/images/echo-show-5-apl.jpg)

---

## How It Works

- **Automatic interface detection:**
  - **Screen-equipped Echo (`ALEXA_PRESENTATION_APL`):** renders an APL `2023.1` interface built entirely with native primitives and `AVG` graphics (no `alexa-layouts`). Displays album cover (`216dp`), dynamic backdrop color sampled from the cover (`FFmpeg 16×16`), 20-segment touch seek bar (`seekTo`), always-visible circular transport controls, and 3 recommendation cards.
  - **Screenless Echo (`AUDIO_PLAYER`):** dispatches `AudioPlayer.Play` (`REPLACE_ALL` / `ENQUEUE`) directives with cover art metadata and physical/touch `PlaybackController` support.
- **Vega OS–compatible media pipeline:** downloads audio-only streams (`yt-dlp` → `.m4a` AAC `+faststart`) and, for APL displays, stream-copies (`-c:v copy -c:a copy`) into a lightweight `320×180` `24 fps` black H.264 wrapper (`.mp4?v=24`) rendered in a `16dp × 9dp` `<Video>` component.
- **Continuous queue & recommendations:** builds upcoming tracks from YouTube Mix (`list=RD{video_id}`) with artist-search fallback, deduplicates repeat titles, and isolates urgent playback jobs from background prebuffering.
- **Per-device playback state & LRU/TTL cache:** maintains per-`device_id` queues (up to 50 tracks, `loop`, `shuffle`) and automatic disk cache pruning by max size, file count, and age.
- **Anti-bot mitigation:** integrates `bgutil-ytdlp-pot-provider`, **Deno** JS runtime, and optional Netscape cookie support (`backend/cookies.txt`).

| Screen Devices (`ALEXA_PRESENTATION_APL`) | Screenless Speakers (`AUDIO_PLAYER`) |
| :---: | :---: |
| ![Echo Show family running Vortex Player](docs/images/echo-show-family-apl.jpg) | ![Screenless Echo speakers running AudioPlayer](docs/images/echo-speakers-audio.jpg) |
| *Echo Show 5, 8, 10 & 15* | *Echo Studio, Echo Dot & Echo Pop* |

```mermaid
flowchart TD
    User["User (Voice / Touch)"] --> Echo["Echo Show / Echo Dot"]
    Echo --> Alexa["Amazon Alexa Cloud"]
    Alexa -- "POST /api/alexa" --> Tunnel["Cloudflare Tunnel / HTTPS Proxy"]
    Tunnel --> API["FastAPI (uvicorn --workers 1)"]

    API --> Handlers["skill_handlers.py"]
    Handlers --> State["Per-device queue & state"]
    Handlers --> Media["yt-dlp + FFmpeg"]
    Media --> POT["pot-provider (PO Token)"]
    Media --> Cache["TTL + LRU Cache (.m4a / .mp4)"]

    Handlers -- "With screen: APL 2023.1" --> Echo
    Handlers -- "Without screen: AudioPlayer" --> Echo
    Echo -- "GET /media/{id}.mp4 or .m4a (HTTP 206)" --> API
```

---

## Project Structure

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
│   │   ├── skill_handlers.py    # Voice intents, UserEvent, AudioPlayer & PlaybackController
│   │   ├── apl_templates.py     # APL 2023.1 templates (animated loader & MusicView player)
│   │   ├── media_service.py     # yt-dlp search, RD Mix, .m4a audio, 24fps MP4 remux & backdrop color
│   │   ├── playback_state.py    # Per-device queue, shuffle/loop & APL state manager
│   │   ├── query_optimizer.py   # Spanish voice query cleanup, deduplication & ranking
│   │   └── cache_manager.py     # Temp cleanup & TTL + LRU cache pruning
│   ├── config/
│   │   └── nginx.conf           # Optional reverse proxy template for Nginx
│   └── tests/                   # Unit test suite (stdlib unittest)
└── skill-package/
    ├── skill.json               # Alexa manifest (APL + Audio Player)
    └── interactionModels/
        └── custom/
            └── es-ES.json       # Spanish interaction model ("vortex player")
```

---

## Deployment with Docker Compose

### 1. Initial setup

```bash
git clone https://github.com/AngeloBarzolaVillamar/VortexPlayerbyAlexa.git
cd VortexPlayerbyAlexa/backend

cp .env.example .env
cp cookies.txt.example cookies.txt
```

Key settings in `backend/.env`:
- `MEDIA_PUBLIC_URL`: public HTTPS URL pointing to `/media` (e.g. `https://alexa.your-domain.com/media`).
- `CLOUDFLARE_TUNNEL_TOKEN`: Cloudflare Zero Trust tunnel token targeting `http://alexa-backend:8000`.
- `VERIFY_ALEXA_SIGNATURE`: `false` for local/simulator testing; `true` for public production deployments.
- `ADMIN_API_KEY`: secret key for authenticating `/api/admin/cache*` via the `X-Admin-Key` header.

If YouTube blocks extractions from your server IP, export valid Netscape-format cookies into `backend/cookies.txt`. If the file only contains sample comments, it is skipped automatically and `pot-provider` handles token generation alone.

### 2. Start services

```bash
cd backend
docker compose up -d --build
curl -s http://localhost:8010/health
```

`docker-compose.yml` starts three services:
- `alexa-backend` (FastAPI on port `8010:8000` with `--workers 1`, required because device queues and prep workers run in-memory).
- `pot-provider` (`brainicism/bgutil-ytdlp-pot-provider` at `http://pot-provider:4416`, internal Compose network only).
- `cloudflared` (Cloudflare Zero Trust tunnel, waiting on backend healthcheck).

### Using Nginx (optional)

If exposing the backend with Nginx instead of `cloudflared`, use [`backend/config/nginx.conf`](backend/config/nginx.conf) as a starting point with two adjustments:
1. Update `proxy_pass` to `http://127.0.0.1:8010` when running Nginx on the host alongside `docker-compose.yml`.
2. Proxy `/media/` through FastAPI (instead of serving directly via `alias`) to preserve readiness waiting (`MEDIA_WAIT_TIMEOUT`), `Cache-Control: no-store` on `4xx` responses, and LRU access-time updates.

---

## Environment Variables

| Variable | Default | Description |
| :--- | :--- | :--- |
| `MEDIA_CACHE_DIR` | `backend/cache` *(Docker: `/var/media/cache`)* | Directory for cached `.m4a` and `.mp4` files. |
| `MEDIA_PUBLIC_URL` | `http://localhost:8000/media` | Public HTTPS base URL used by Alexa devices to fetch media. |
| `COOKIES_FILE` | `backend/cookies.txt` *(Docker: `/etc/alexa-media/cookies.txt`)* | Path to Netscape YouTube cookies file. |
| `POT_PROVIDER_URL` | `http://127.0.0.1:4416` *(Compose: `http://pot-provider:4416`)* | Internal URL for `bgutil-ytdlp-pot-provider`. |
| `VERIFY_ALEXA_SIGNATURE` | `false` | Validates Amazon Alexa request signatures and certificates (`true` in production). |
| `MEDIA_CACHE_MAX_GB` | `3.0` | Disk cache quota before LRU eviction triggers. |
| `MEDIA_CACHE_MAX_FILES` | `50` | Maximum number of cached files before LRU eviction. |
| `MEDIA_CACHE_MAX_AGE_HOURS` | `48` | File retention TTL in hours. |
| `AUDIO_PREWAIT_SECONDS` | `2.5` | Brief wait window in voice turns before returning `AudioPlayer.Play`. |
| `MEDIA_WAIT_TIMEOUT` | `15` | Max wait in `GET /media/{filename}` while track preparation completes. |
| `MEDIA_PREP_TIMEOUT` | `120` | Max polling duration for the APL loading screen (`checkVideoReady`). |
| `ADMIN_API_KEY` | *(empty)* | `X-Admin-Key` header token protecting `/api/admin/cache*` (open if unset). |
| `CLOUDFLARE_TUNNEL_TOKEN` | — | Tunnel token used by the `cloudflared` Compose service. |

---

## HTTP Endpoints

| Method | Path | Description |
| :--- | :--- | :--- |
| `GET`, `HEAD` | `/` | Basic service status. |
| `GET`, `HEAD` | `/api/alexa` | Webhook reachability probe. |
| `POST` | `/api/alexa` | Main Amazon Alexa Skill webhook. |
| `GET`, `HEAD` | `/media/{filename}` | Streams `.m4a` / `.mp4` with `Accept-Ranges: bytes` (HTTP 206) and `Cache-Control: no-store` on `>= 400`. |
| `GET`, `HEAD` | `/health` | Server health, active engine string, and cache metrics. |
| `GET` | `/api/admin/cache` | Current cache statistics. |
| `POST` | `/api/admin/cache/clean` | Triggers manual cache pruning down to 50%. |

---

## Alexa Developer Console Setup

Follow [CONFIGURACION_ALEXA_DEVELOPER.md](CONFIGURACION_ALEXA_DEVELOPER.md) (Spanish setup guide) and import [`skill-package/interactionModels/custom/es-ES.json`](skill-package/interactionModels/custom/es-ES.json) with invocation name `vortex player` (interfaces required: **Alexa Presentation Language** and **Audio Player**).

Example Spanish voice commands:
- *"Alexa, abre vortex player"*
- *"Alexa, pon Coldplay en vortex player"*
- *"Alexa, qué sigue"* / *"pon la 2"*
- *"Alexa, siguiente"*, *"anterior"*, *"repite"*, *"pausa"*, *"continúa"*, *"modo aleatorio"*, *"repetir canción"*

---

## Tests

The unit test suite uses Python's standard-library `unittest` with no external test dependencies required:

```bash
cd backend
python -m unittest discover -s tests -v
```

---

## License

[MIT](LICENSE) — see [CHANGELOG.md](CHANGELOG.md) for release history.
