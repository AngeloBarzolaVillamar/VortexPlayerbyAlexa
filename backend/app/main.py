import asyncio
import hmac
import logging
import os
import time
from contextlib import asynccontextmanager

from ask_sdk_core.serialize import DefaultSerializer
from ask_sdk_core.skill_builder import SkillBuilder
from ask_sdk_model import RequestEnvelope
from ask_sdk_webservice_support.verifier import RequestVerifier, VerificationException
from dotenv import load_dotenv
from fastapi import Depends, FastAPI, Header, HTTPException, Request, status
from fastapi.concurrency import run_in_threadpool
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse

load_dotenv()

from app.cache_manager import CACHE_DIR, clean_temp_files, get_cache_stats, prune_cache, touch_file
from app.skill_handlers import (
    CancelOrStopIntentHandler,
    CatchAllExceptionHandler,
    FallbackIntentHandler,
    HelpIntentHandler,
    LaunchRequestHandler,
    LoopIntentHandler,
    NextIntentHandler,
    PauseIntentHandler,
    PlayMusicIntentHandler,
    PlaybackControllerNextHandler,
    PlaybackControllerPauseHandler,
    PlaybackControllerPlayHandler,
    PlaybackControllerPreviousHandler,
    PlaybackFailedHandler,
    PlaybackFinishedHandler,
    PlaybackNearlyFinishedHandler,
    PlaybackStartedHandler,
    PlaybackStoppedHandler,
    PreviousIntentHandler,
    ResumeIntentHandler,
    SelectRecommendationIntentHandler,
    SessionEndedRequestHandler,
    ShuffleIntentHandler,
    StartOverOrRepeatIntentHandler,
    SystemExceptionEncounteredHandler,
    UserEventHandler,
    WhatsUpNextIntentHandler,
    media_svc,
)

logger = logging.getLogger("alexa_server")
logging.basicConfig(level=logging.INFO)


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Ciclo de vida del servidor: inicializa y poda la caché al arrancar."""
    logger.info("Iniciando servidor Vortex Audio. Ejecutando limpieza inicial de caché...")
    clean_temp_files()
    prune_cache()
    yield


app = FastAPI(
    title="Vortex Player - Alexa Audio & Cover Art Server",
    description="Backend ligero basado en AudioPlayer, carátulas y yt-dlp.",
    version="2.0.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["*"],
)


@app.middleware("http")
async def add_streaming_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers["Access-Control-Allow-Origin"] = "*"
    response.headers["Access-Control-Allow-Methods"] = "GET, HEAD, OPTIONS"
    response.headers["Access-Control-Allow-Headers"] = "Range, Content-Range, Content-Type, Accept-Encoding"
    response.headers["Accept-Ranges"] = "bytes"
    if response.status_code >= 400 and request.url.path.startswith("/media/"):
        response.headers["Cache-Control"] = "no-store, no-cache, max-age=0"
    return response


MEDIA_WAIT_TIMEOUT = float(os.getenv("MEDIA_WAIT_TIMEOUT", "15"))
VERIFY_SIGNATURE = os.getenv("VERIFY_ALEXA_SIGNATURE", "false").lower() == "true"
ADMIN_API_KEY = os.getenv("ADMIN_API_KEY", "").strip()


def require_admin_key(x_admin_key: str = Header(default="")) -> None:
    if ADMIN_API_KEY and not hmac.compare_digest(x_admin_key, ADMIN_API_KEY):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="No autorizado")


@app.get("/media/{filename}")
@app.head("/media/{filename}")
async def serve_media(filename: str):
    safe = os.path.basename(filename)
    if safe != filename:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND)
    video_id, ext = os.path.splitext(safe)
    ext = ext.lstrip(".")
    if ext not in ("m4a", "mp4"):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND)
    path = os.path.join(CACHE_DIR, safe)

    if not media_svc.is_media_cached(video_id, ext):
        started = time.monotonic()
        logger.info("GET /media/%s: archivo aún no listo; espera máxima %.1fs", safe, MEDIA_WAIT_TIMEOUT)
        while not media_svc.is_media_cached(video_id, ext):
            if media_svc.is_media_failed(video_id, ext):
                raise HTTPException(status_code=404, detail="Preparación fallida")
            if time.monotonic() - started > MEDIA_WAIT_TIMEOUT:
                raise HTTPException(status_code=404, detail="Medio todavía no preparado")
            await asyncio.sleep(0.15)
        logger.info("%s disponible después de %.1fs", safe, time.monotonic() - started)

    touch_file(path)
    media_type = "audio/mp4" if ext == "m4a" else "video/mp4"
    return FileResponse(path, media_type=media_type)


sb = SkillBuilder()
sb.add_request_handler(LaunchRequestHandler())
sb.add_request_handler(PlayMusicIntentHandler())
sb.add_request_handler(WhatsUpNextIntentHandler())
sb.add_request_handler(SelectRecommendationIntentHandler())
sb.add_request_handler(NextIntentHandler())
sb.add_request_handler(PreviousIntentHandler())
sb.add_request_handler(StartOverOrRepeatIntentHandler())
sb.add_request_handler(PauseIntentHandler())
sb.add_request_handler(ResumeIntentHandler())
sb.add_request_handler(LoopIntentHandler())
sb.add_request_handler(ShuffleIntentHandler())
sb.add_request_handler(HelpIntentHandler())
sb.add_request_handler(CancelOrStopIntentHandler())
sb.add_request_handler(FallbackIntentHandler())
sb.add_request_handler(UserEventHandler())
sb.add_request_handler(PlaybackStartedHandler())
sb.add_request_handler(PlaybackNearlyFinishedHandler())
sb.add_request_handler(PlaybackFinishedHandler())
sb.add_request_handler(PlaybackStoppedHandler())
sb.add_request_handler(PlaybackFailedHandler())
sb.add_request_handler(PlaybackControllerPlayHandler())
sb.add_request_handler(PlaybackControllerPauseHandler())
sb.add_request_handler(PlaybackControllerNextHandler())
sb.add_request_handler(PlaybackControllerPreviousHandler())
sb.add_request_handler(SessionEndedRequestHandler())
sb.add_request_handler(SystemExceptionEncounteredHandler())
sb.add_exception_handler(CatchAllExceptionHandler())
skill = sb.create()

_request_verifier = RequestVerifier()
_serializer = DefaultSerializer()


def _invoke_alexa_sync(body_str: str) -> dict:
    request_envelope = _serializer.deserialize(body_str, RequestEnvelope)
    req = request_envelope.request
    intent_name = getattr(getattr(req, "intent", None), "name", None)
    logger.info("===> Alexa Request: type=%s, intent=%s", req.object_type, intent_name)
    response_envelope = skill.invoke(request_envelope=request_envelope, context=None)
    return _serializer.serialize(response_envelope)


@app.post("/api/alexa")
async def alexa_webhook(request: Request):
    """Endpoint principal llamado por Amazon Alexa Cloud vía HTTPS Webhook."""
    headers = dict(request.headers)
    body_bytes = await request.body()
    body_str = body_bytes.decode("utf-8")

    if VERIFY_SIGNATURE:
        cert_url = headers.get("signaturecertchainurl")
        signature = headers.get("signature")

        if not cert_url or not signature:
            logger.warning("Petición rechazada: Cabeceras de firma ausentes.")
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Cabeceras de firma requeridas por Amazon ausentes.",
            )

        try:
            await run_in_threadpool(
                _request_verifier.verify,
                cert_url=cert_url,
                signature=signature,
                body=body_str,
            )
        except VerificationException as ve:
            logger.error("Firma criptográfica de Alexa inválida: %s", ve)
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Fallo en la verificación de firma: {ve}",
            )
        except Exception as e:
            logger.error("Error inesperado validando firma: %s", e)
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Error verificando certificado.",
            )

    try:
        response_data = await run_in_threadpool(_invoke_alexa_sync, body_str)
        return JSONResponse(content=response_data)
    except Exception as e:
        logger.error("Error procesando invocación de la skill: %s", e, exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Error interno procesando la skill.",
        )


@app.get("/")
@app.head("/")
def root():
    return {"status": "ok", "service": "Vortex Player Audio Server"}


@app.get("/api/alexa")
@app.head("/api/alexa")
def alexa_probe():
    return {"status": "ok", "message": "Endpoint listo para recibir peticiones POST de Alexa"}


@app.get("/health")
@app.head("/health")
def health():
    return {
        "status": "healthy",
        "engine": "FastAPI + yt-dlp + MusicView APL (Minimalist Cover & Timeline)",
        "verify_signature": VERIFY_SIGNATURE,
        "cache": get_cache_stats(),
    }


@app.get("/api/admin/cache", dependencies=[Depends(require_admin_key)])
def admin_cache_stats():
    """Retorna las estadísticas del almacenamiento y uso de caché."""
    return get_cache_stats()


@app.post("/api/admin/cache/clean", dependencies=[Depends(require_admin_key)])
def admin_cache_clean():
    """Fuerza la poda y limpieza de archivos temporales/expirados."""
    res = prune_cache(target_ratio=0.5)
    return {"status": "ok", "result": res, "stats": get_cache_stats()}
