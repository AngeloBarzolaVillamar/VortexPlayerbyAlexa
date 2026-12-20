import logging
import os
import threading
import time
from typing import List, Optional

from ask_sdk_core.dispatch_components import AbstractExceptionHandler, AbstractRequestHandler
from ask_sdk_core.handler_input import HandlerInput
from ask_sdk_core.utils import is_intent_name, is_request_type
from ask_sdk_model import Response
from ask_sdk_model.interfaces.alexa.presentation.apl import (
    AudioTrack,
    ControlMediaCommand,
    ExecuteCommandsDirective,
    PlayMediaCommand,
    RenderDocumentDirective,
    SendEventCommand,
    SetValueCommand,
)
from ask_sdk_model.interfaces.audioplayer import (
    AudioItem,
    AudioItemMetadata,
    PlayBehavior,
    PlayDirective,
    StopDirective,
    Stream,
)
from ask_sdk_model.interfaces.display import Image, ImageInstance

from app.apl_templates import get_loading_apl_document, get_music_apl_document
from app.media_service import MediaService
from app.playback_state import PlaybackStateManager

logger = logging.getLogger("skill_handlers")

media_svc = MediaService()
playback_state = PlaybackStateManager()

AUDIO_PREWAIT_SECONDS = float(os.getenv("AUDIO_PREWAIT_SECONDS", "2.5"))
MEDIA_PREP_TIMEOUT = float(os.getenv("MEDIA_PREP_TIMEOUT", "120"))


def get_device_id(handler_input: Optional[HandlerInput]) -> str:
    if not handler_input or not getattr(handler_input, "request_envelope", None):
        return "default"
    ctx = getattr(handler_input.request_envelope, "context", None)
    system = getattr(ctx, "system", None) if ctx else None
    device = getattr(system, "device", None) if system else None
    device_id = getattr(device, "device_id", None) if device else None
    if isinstance(device_id, str) and device_id:
        return device_id
    user = getattr(system, "user", None) if system else None
    user_id = getattr(user, "user_id", None) if user else None
    if isinstance(user_id, str) and user_id:
        return user_id
    return "default"


def device_supports_apl(handler_input: Optional[HandlerInput]) -> bool:
    if not handler_input or not getattr(handler_input, "request_envelope", None):
        return False
    ctx = getattr(handler_input.request_envelope, "context", None)
    system = getattr(ctx, "system", None) if ctx else None
    device = getattr(system, "device", None) if system else None
    supported = getattr(device, "supported_interfaces", None) if device else None
    return getattr(supported, "alexa_presentation_apl", None) is not None


def get_apl_context_token(handler_input: Optional[HandlerInput]) -> Optional[str]:
    if not handler_input or not getattr(handler_input, "request_envelope", None):
        return None
    req = getattr(handler_input.request_envelope, "request", None)
    req_token = getattr(req, "token", None) if req else None
    if isinstance(req_token, str) and req_token:
        return req_token
    ctx = getattr(handler_input.request_envelope, "context", None)
    apl_ctx = getattr(ctx, "alexa_presentation_apl", None) if ctx else None
    ctx_token = getattr(apl_ctx, "token", None) if apl_ctx else None
    if isinstance(ctx_token, str) and ctx_token:
        return ctx_token
    return None


def get_audio_player_context(handler_input: Optional[HandlerInput]) -> tuple[Optional[str], Optional[int]]:
    if not handler_input or not getattr(handler_input, "request_envelope", None):
        return None, None
    ctx = getattr(handler_input.request_envelope, "context", None)
    ap = getattr(ctx, "audio_player", None) if ctx else None
    if not ap:
        return None, None
    token = getattr(ap, "token", None)
    offset = getattr(ap, "offset_in_milliseconds", None)
    return (token if isinstance(token, str) else None), (int(offset) if isinstance(offset, (int, float)) else None)


def _build_cover_image(track: dict) -> Optional[Image]:
    thumb = track.get("thumbnail")
    if isinstance(thumb, str) and thumb.startswith("https://"):
        return Image(
            content_description=track.get("title") or "Carátula",
            sources=[ImageInstance(url=thumb)],
        )
    return None


def _build_play_directive(
    track: dict,
    token: str,
    play_behavior=PlayBehavior.REPLACE_ALL,
    offset_ms: int = 0,
    expected_previous_token: Optional[str] = None,
) -> PlayDirective:
    audio_url = media_svc.public_url_for(track["id"], "m4a")
    cover = _build_cover_image(track)
    metadata = AudioItemMetadata(
        title=track.get("title") or "Música",
        subtitle=track.get("channel") or "YouTube",
        art=cover,
        background_image=cover,
    )
    stream = Stream(
        token=token,
        url=audio_url,
        offset_in_milliseconds=max(0, int(offset_ms or 0)),
        expected_previous_token=expected_previous_token,
    )
    return PlayDirective(
        play_behavior=play_behavior,
        audio_item=AudioItem(stream=stream, metadata=metadata),
    )


def _ensure_recommendations(device_id: str, track: dict, *, limit: int = 6) -> List[dict]:
    if playback_state.needs_more_tracks(device_id, threshold=limit):
        related = media_svc.get_related_suggestions(
            current_video_id=track["id"],
            title=track.get("title") or "",
            channel=track.get("channel") or "",
            exclude_ids=playback_state.get_played_ids(device_id),
            exclude_titles=playback_state.get_played_titles(device_id),
            limit=limit,
        )
        if isinstance(related, list) and related:
            playback_state.append_suggestions(device_id, related)
    return playback_state.get_upcoming(device_id, limit=3)


def _resolve_backdrop_color(track: dict) -> str:
    try:
        color = media_svc.extract_backdrop_color(track.get("id"), track.get("thumbnail"))
        if isinstance(color, str) and color.startswith("#") and len(color) in (7, 9):
            return color
    except Exception:
        pass
    return "#0B0F17"


def _prebuffer_upcoming(device_id: str, current_id: str, *, for_apl: bool) -> None:
    upcoming = playback_state.get_upcoming(device_id, limit=2)
    for item in upcoming:
        vid = item.get("id")
        if not vid or vid == current_id:
            continue
        if for_apl:
            media_svc.prebuffer_apl_track(vid, priority=1)
            _resolve_backdrop_color(item)
        else:
            media_svc.prebuffer_audio(vid, priority=1)


def _refill_queue_async(device_id: str, track: dict, *, for_apl: bool) -> None:
    def _worker():
        try:
            _ensure_recommendations(device_id, track, limit=6)
            _prebuffer_upcoming(device_id, track["id"], for_apl=for_apl)
        except Exception as exc:
            logger.warning("Error rellenando cola en segundo plano: %s", exc)

    threading.Thread(target=_worker, daemon=True, name="QueueRefillWorker").start()


def _build_in_place_commands(track: dict, upcoming: List[dict]) -> list:
    s0 = upcoming[0] if len(upcoming) > 0 else {}
    s1 = upcoming[1] if len(upcoming) > 1 else {}
    s2 = upcoming[2] if len(upcoming) > 2 else {}
    video_url = media_svc.public_url_for(track["id"], "mp4")

    return [
        ControlMediaCommand(component_id="mainVideoPlayer", command="pause"),
        SetValueCommand(component_id="rootContainer", object_property="isLoading", value=False),
        SetValueCommand(component_id="rootContainer", object_property="progressTime", value=0),
        SetValueCommand(component_id="rootContainer", object_property="progressDuration", value=0),
        SetValueCommand(component_id="rootContainer", object_property="currentTitle", value=track.get("title") or "Música"),
        SetValueCommand(component_id="rootContainer", object_property="currentSubtitle", value=track.get("channel") or "YouTube"),
        SetValueCommand(component_id="rootContainer", object_property="currentPoster", value=track.get("thumbnail") or ""),
        SetValueCommand(component_id="rootContainer", object_property="backdropColor", value=_resolve_backdrop_color(track)),
        SetValueCommand(component_id="rootContainer", object_property="sugg0Id", value=s0.get("id", "")),
        SetValueCommand(component_id="rootContainer", object_property="sugg0Title", value=s0.get("title", "")),
        SetValueCommand(component_id="rootContainer", object_property="sugg0Channel", value=s0.get("channel", "")),
        SetValueCommand(component_id="rootContainer", object_property="sugg0Visible", value=bool(s0.get("id"))),
        SetValueCommand(component_id="rootContainer", object_property="sugg1Id", value=s1.get("id", "")),
        SetValueCommand(component_id="rootContainer", object_property="sugg1Title", value=s1.get("title", "")),
        SetValueCommand(component_id="rootContainer", object_property="sugg1Channel", value=s1.get("channel", "")),
        SetValueCommand(component_id="rootContainer", object_property="sugg1Visible", value=bool(s1.get("id"))),
        SetValueCommand(component_id="rootContainer", object_property="sugg2Id", value=s2.get("id", "")),
        SetValueCommand(component_id="rootContainer", object_property="sugg2Title", value=s2.get("title", "")),
        SetValueCommand(component_id="rootContainer", object_property="sugg2Channel", value=s2.get("channel", "")),
        SetValueCommand(component_id="rootContainer", object_property="sugg2Visible", value=bool(s2.get("id"))),
        SetValueCommand(component_id="mainVideoPlayer", object_property="source", value=[video_url], delay=800),
        ControlMediaCommand(component_id="mainVideoPlayer", command="play", delay=200),
    ]


def _respond_apl_track(
    handler_input: HandlerInput,
    device_id: str,
    track: dict,
    *,
    speech: Optional[str] = None,
    allow_in_place: bool = False,
) -> Response:
    """Prepara el MP4 ultraligero y renderiza o actualiza en sitio la pantalla APL."""
    video_id = track["id"]
    media_svc.prebuffer_apl_track(video_id, priority=0)
    media_svc.wait_for_media(video_id, ext="mp4", timeout=AUDIO_PREWAIT_SECONDS)
    ready = media_svc.is_media_cached(video_id, "mp4")

    upcoming = _ensure_recommendations(device_id, track, limit=5) if ready else playback_state.get_upcoming(device_id, limit=3)
    if not ready:
        _refill_queue_async(device_id, track, for_apl=True)
    else:
        _prebuffer_upcoming(device_id, video_id, for_apl=True)

    context_token = get_apl_context_token(handler_input)
    reusable_token = (
        playback_state.can_update_apl_in_place(device_id, context_token)
        if (allow_in_place and ready)
        else None
    )
    needs_clean_bridge = (
        ready
        and not allow_in_place
        and not reusable_token
        and playback_state.has_active_apl_video(device_id, context_token)
    )

    builder = handler_input.response_builder
    if speech:
        builder = builder.speak(speech)

    if reusable_token:
        logger.info("MusicView: actualizando APL en sitio (%s) para %s.", reusable_token, video_id)
        return builder.add_directive(
            ExecuteCommandsDirective(
                token=reusable_token,
                commands=_build_in_place_commands(track, upcoming),
            )
        ).response

    backdrop_color = _resolve_backdrop_color(track)
    if ready and not needs_clean_bridge:
        token = playback_state.register_apl_document(device_id, video_id, is_loading=False)
        doc = get_music_apl_document(
            video_url=media_svc.public_url_for(video_id, "mp4"),
            title=track.get("title") or "Música",
            channel=track.get("channel") or "YouTube",
            thumbnail_url=track.get("thumbnail") or "",
            suggestions=upcoming,
            backdrop_color=backdrop_color,
        )
        logger.info("MusicView: %s listo; montando documento APL (%s).", video_id, token)
    else:
        token = playback_state.register_apl_document(device_id, video_id, is_loading=True)
        doc = get_loading_apl_document(
            video_id=video_id,
            title=track.get("title") or "Preparando audio",
            channel=track.get("channel") or "YouTube",
            thumbnail_url=track.get("thumbnail") or "",
            check_delay_ms=500 if needs_clean_bridge else 1500,
            backdrop_color=backdrop_color,
        )
        logger.info(
            "MusicView: %s (%s); mostrando pantalla de transición (%s).",
            video_id,
            "desmonte seguro de Video" if needs_clean_bridge else "aún preparándose",
            token,
        )

    return builder.add_directive(RenderDocumentDirective(token=token, document=doc)).response


def _respond_audioplayer_track(
    handler_input: HandlerInput,
    device_id: str,
    track: dict,
    token: str,
    *,
    speech: Optional[str] = None,
    offset_ms: int = 0,
    include_should_end_session: bool = True,
) -> Response:
    media_svc.prebuffer_audio(track["id"], priority=0)
    media_svc.wait_for_audio(track["id"], timeout=AUDIO_PREWAIT_SECONDS)
    _prebuffer_upcoming(device_id, track["id"], for_apl=False)

    builder = handler_input.response_builder
    if speech:
        builder = builder.speak(speech)
    builder = builder.add_directive(
        _build_play_directive(
            track=track,
            token=token,
            play_behavior=PlayBehavior.REPLACE_ALL,
            offset_ms=offset_ms,
        )
    )
    if include_should_end_session:
        builder = builder.set_should_end_session(True)
    return builder.response


def _advance_and_play(
    handler_input: HandlerInput,
    device_id: str,
    *,
    use_apl: bool,
    include_should_end_session: bool = True,
) -> Optional[Response]:
    advanced = playback_state.advance_next(device_id)
    if not advanced:
        current = playback_state.get_current(device_id)
        if current:
            _ensure_recommendations(device_id, current[0], limit=6)
            advanced = playback_state.advance_next(device_id)
    if not advanced:
        return None
    track, token = advanced
    if playback_state.needs_more_tracks(device_id, threshold=2):
        _refill_queue_async(device_id, track, for_apl=use_apl)
    if use_apl:
        return _respond_apl_track(handler_input, device_id, track)
    return _respond_audioplayer_track(
        handler_input,
        device_id,
        track,
        token,
        include_should_end_session=include_should_end_session,
    )


class LaunchRequestHandler(AbstractRequestHandler):
    def can_handle(self, handler_input: HandlerInput) -> bool:
        return is_request_type("LaunchRequest")(handler_input)

    def handle(self, handler_input: HandlerInput) -> Response:
        return (
            handler_input.response_builder
            .speak("Bienvenido a Vortex Player. ¿Qué canción o artista quieres escuchar?")
            .ask("Puedes decir: pon Bad Bunny, o reproduce Bohemian Rhapsody.")
            .response
        )


class PlayMusicIntentHandler(AbstractRequestHandler):
    """Atiende PlayVideoIntent y PlayAudioIntent: APL minimalista en Echo Show o AudioPlayer sin pantalla."""

    def can_handle(self, handler_input: HandlerInput) -> bool:
        return (
            is_intent_name("PlayAudioIntent")(handler_input)
            or is_intent_name("PlayVideoIntent")(handler_input)
        )

    def handle(self, handler_input: HandlerInput) -> Response:
        intent = getattr(handler_input.request_envelope.request, "intent", None)
        slots = getattr(intent, "slots", None) or {}
        query_slot = slots.get("query")
        query = query_slot.value if query_slot and getattr(query_slot, "value", None) else None

        if not query:
            return (
                handler_input.response_builder
                .speak("¿Qué música te gustaría escuchar? Dime por ejemplo: pon, seguido del título o artista.")
                .ask("Dime por ejemplo: pon Shakira, o reproduce Coldplay.")
                .response
            )

        track_info = media_svc.search_video(query, mode="audio")
        if not track_info:
            return (
                handler_input.response_builder
                .speak(f"No encontré resultados para {query}. ¿Quieres probar con otra canción o artista?")
                .ask("Dime por ejemplo: pon, seguido de otro título.")
                .response
            )

        track_info["thumbnail"] = media_svc.resolve_best_thumbnail(track_info["id"], track_info.get("thumbnail"))
        device_id = get_device_id(handler_input)
        track, token = playback_state.start_queue(device_id, track_info, [])
        use_apl = device_supports_apl(handler_input)

        if use_apl:
            return _respond_apl_track(handler_input, device_id, track)

        _refill_queue_async(device_id, track, for_apl=False)
        return _respond_audioplayer_track(
            handler_input,
            device_id,
            track,
            token,
            speech=f"Reproduciendo {track['title']}",
            offset_ms=0,
        )


class WhatsUpNextIntentHandler(AbstractRequestHandler):
    """Informa las próximas recomendaciones y, si hay pantalla APL, muestra las tarjetas."""

    def can_handle(self, handler_input: HandlerInput) -> bool:
        return is_intent_name("WhatsUpNextIntent")(handler_input)

    def handle(self, handler_input: HandlerInput) -> Response:
        device_id = get_device_id(handler_input)
        current = playback_state.get_current(device_id)
        if not current:
            return (
                handler_input.response_builder
                .speak("Aún no hay música en reproducción. Dime qué artista o canción quieres poner.")
                .ask("Dime por ejemplo: pon Coldplay.")
                .response
            )

        upcoming = _ensure_recommendations(device_id, current[0], limit=5)
        if not upcoming:
            return (
                handler_input.response_builder
                .speak("No tengo recomendaciones pendientes en la cola. Dime qué canción quieres poner ahora.")
                .ask("¿Qué canción pongo?")
                .response
            )

        spoken_items = [
            f"{idx + 1}, {item.get('title')} de {item.get('channel')}"
            for idx, item in enumerate(upcoming[:3])
        ]
        speech = (
            "Las siguientes recomendaciones son: "
            + "; ".join(spoken_items)
            + ". Dime el número que quieres escuchar, o di continúa."
        )
        return handler_input.response_builder.speak(speech).ask("¿Cuál quieres poner? Puedes decir: pon la 1.").response


class SelectRecommendationIntentHandler(AbstractRequestHandler):
    """Permite seleccionar por voz la recomendación 1, 2 o 3 ('pon la dos')."""

    def can_handle(self, handler_input: HandlerInput) -> bool:
        return is_intent_name("SelectRecommendationIntent")(handler_input)

    def handle(self, handler_input: HandlerInput) -> Response:
        device_id = get_device_id(handler_input)
        intent = getattr(handler_input.request_envelope.request, "intent", None)
        slots = getattr(intent, "slots", None) or {}
        num_slot = slots.get("number")
        raw_num = getattr(num_slot, "value", None) if num_slot else None
        try:
            idx = int(raw_num) - 1
        except (TypeError, ValueError):
            idx = -1

        if idx < 0:
            return (
                handler_input.response_builder
                .speak("Dime el número de la recomendación que quieres poner, por ejemplo: pon la 1.")
                .ask("¿Qué número quieres escuchar?")
                .response
            )

        selected = playback_state.select_track(device_id, upcoming_index=idx)
        if not selected:
            return (
                handler_input.response_builder
                .speak("No encontré esa recomendación en la cola. Dime qué canción quieres escuchar.")
                .ask("¿Qué música pongo?")
                .response
            )

        track, token = selected
        use_apl = device_supports_apl(handler_input)
        if use_apl:
            return _respond_apl_track(handler_input, device_id, track)
        return _respond_audioplayer_track(handler_input, device_id, track, token)


class NextIntentHandler(AbstractRequestHandler):
    def can_handle(self, handler_input: HandlerInput) -> bool:
        return (
            is_intent_name("AMAZON.NextIntent")(handler_input)
            or is_intent_name("VortexNextIntent")(handler_input)
        )

    def handle(self, handler_input: HandlerInput) -> Response:
        device_id = get_device_id(handler_input)
        use_apl = device_supports_apl(handler_input)
        res = _advance_and_play(handler_input, device_id, use_apl=use_apl, include_should_end_session=True)
        if res:
            return res
        return (
            handler_input.response_builder
            .speak("No tengo más canciones en la cola. Dime qué quieres escuchar ahora.")
            .ask("¿Qué canción o artista pongo?")
            .response
        )


class PreviousIntentHandler(AbstractRequestHandler):
    def can_handle(self, handler_input: HandlerInput) -> bool:
        return is_intent_name("AMAZON.PreviousIntent")(handler_input)

    def handle(self, handler_input: HandlerInput) -> Response:
        device_id = get_device_id(handler_input)
        use_apl = device_supports_apl(handler_input)
        _, observed_offset = get_audio_player_context(handler_input)
        prev = playback_state.step_previous(device_id, observed_offset_ms=0 if use_apl else observed_offset)
        if not prev:
            return (
                handler_input.response_builder
                .speak("No hay una canción anterior. Dime qué quieres escuchar.")
                .ask("¿Qué canción pongo?")
                .response
            )
        track, token = prev
        if use_apl:
            return _respond_apl_track(handler_input, device_id, track)
        return _respond_audioplayer_track(handler_input, device_id, track, token)


class StartOverOrRepeatIntentHandler(AbstractRequestHandler):
    def can_handle(self, handler_input: HandlerInput) -> bool:
        return (
            is_intent_name("AMAZON.StartOverIntent")(handler_input)
            or is_intent_name("AMAZON.RepeatIntent")(handler_input)
        )

    def handle(self, handler_input: HandlerInput) -> Response:
        device_id = get_device_id(handler_input)
        if device_supports_apl(handler_input):
            ctx_token = get_apl_context_token(handler_input)
            reusable = playback_state.can_update_apl_in_place(device_id, ctx_token)
            if reusable:
                return handler_input.response_builder.add_directive(
                    ExecuteCommandsDirective(
                        token=reusable,
                        commands=[
                            ControlMediaCommand(component_id="mainVideoPlayer", command="seekTo", value=0),
                            ControlMediaCommand(component_id="mainVideoPlayer", command="play"),
                        ],
                    )
                ).response

        restarted = playback_state.restart_current(device_id)
        if not restarted:
            return (
                handler_input.response_builder
                .speak("No hay ninguna canción reproduciéndose. Dime qué quieres escuchar.")
                .ask("¿Qué canción pongo?")
                .response
            )
        track, token = restarted
        if device_supports_apl(handler_input):
            return _respond_apl_track(handler_input, device_id, track)
        return _respond_audioplayer_track(handler_input, device_id, track, token)


class PauseIntentHandler(AbstractRequestHandler):
    def can_handle(self, handler_input: HandlerInput) -> bool:
        return is_intent_name("AMAZON.PauseIntent")(handler_input)

    def handle(self, handler_input: HandlerInput) -> Response:
        device_id = get_device_id(handler_input)
        ctx_token = get_apl_context_token(handler_input)
        if device_supports_apl(handler_input) and ctx_token:
            return (
                handler_input.response_builder
                .add_directive(
                    ExecuteCommandsDirective(
                        token=ctx_token,
                        commands=[ControlMediaCommand(component_id="mainVideoPlayer", command="pause")],
                    )
                )
                .response
            )
        _, offset_ms = get_audio_player_context(handler_input)
        if offset_ms is not None:
            playback_state.set_offset(device_id, offset_ms)
        return (
            handler_input.response_builder
            .add_directive(StopDirective())
            .set_should_end_session(True)
            .response
        )


class ResumeIntentHandler(AbstractRequestHandler):
    def can_handle(self, handler_input: HandlerInput) -> bool:
        return is_intent_name("AMAZON.ResumeIntent")(handler_input)

    def handle(self, handler_input: HandlerInput) -> Response:
        device_id = get_device_id(handler_input)
        ctx_token = get_apl_context_token(handler_input)
        if device_supports_apl(handler_input) and ctx_token:
            return handler_input.response_builder.add_directive(
                ExecuteCommandsDirective(
                    token=ctx_token,
                    commands=[ControlMediaCommand(component_id="mainVideoPlayer", command="play")],
                )
            ).response

        resumed = playback_state.resume_current(device_id)
        if not resumed:
            return (
                handler_input.response_builder
                .speak("No tengo ninguna canción pausada. Dime qué quieres escuchar.")
                .ask("¿Qué canción pongo?")
                .response
            )
        track, token, offset_ms = resumed
        if device_supports_apl(handler_input):
            return _respond_apl_track(handler_input, device_id, track)
        return _respond_audioplayer_track(handler_input, device_id, track, token, offset_ms=offset_ms)


class LoopIntentHandler(AbstractRequestHandler):
    def can_handle(self, handler_input: HandlerInput) -> bool:
        return (
            is_intent_name("AMAZON.LoopOnIntent")(handler_input)
            or is_intent_name("AMAZON.LoopOffIntent")(handler_input)
        )

    def handle(self, handler_input: HandlerInput) -> Response:
        device_id = get_device_id(handler_input)
        is_on = is_intent_name("AMAZON.LoopOnIntent")(handler_input)
        mode = playback_state.set_loop_mode(device_id, "all" if is_on else "off")
        msg = "Repetición activada." if mode == "all" else "Repetición desactivada."
        builder = handler_input.response_builder.speak(msg)
        if not device_supports_apl(handler_input):
            builder = builder.set_should_end_session(True)
        return builder.response


class ShuffleIntentHandler(AbstractRequestHandler):
    def can_handle(self, handler_input: HandlerInput) -> bool:
        return (
            is_intent_name("AMAZON.ShuffleOnIntent")(handler_input)
            or is_intent_name("AMAZON.ShuffleOffIntent")(handler_input)
        )

    def handle(self, handler_input: HandlerInput) -> Response:
        device_id = get_device_id(handler_input)
        is_on = is_intent_name("AMAZON.ShuffleOnIntent")(handler_input)
        enabled = playback_state.set_shuffle(device_id, is_on)
        msg = "Modo aleatorio activado." if enabled else "Modo aleatorio desactivado."
        builder = handler_input.response_builder.speak(msg)
        if not device_supports_apl(handler_input):
            builder = builder.set_should_end_session(True)
        return builder.response


class CancelOrStopIntentHandler(AbstractRequestHandler):
    def can_handle(self, handler_input: HandlerInput) -> bool:
        return (
            is_intent_name("AMAZON.CancelIntent")(handler_input)
            or is_intent_name("AMAZON.StopIntent")(handler_input)
        )

    def handle(self, handler_input: HandlerInput) -> Response:
        device_id = get_device_id(handler_input)
        _, offset_ms = get_audio_player_context(handler_input)
        if offset_ms is not None:
            playback_state.set_offset(device_id, offset_ms)
        return (
            handler_input.response_builder
            .speak("Deteniendo.")
            .add_directive(StopDirective())
            .set_should_end_session(True)
            .response
        )


class HelpIntentHandler(AbstractRequestHandler):
    def can_handle(self, handler_input: HandlerInput) -> bool:
        return is_intent_name("AMAZON.HelpIntent")(handler_input)

    def handle(self, handler_input: HandlerInput) -> Response:
        return (
            handler_input.response_builder
            .speak(
                "Soy Vortex Player. Di pon seguido del artista o canción. "
                "También puedes preguntarme qué sigue, decir pon la 2, o tocar la pantalla para ver controles y recomendaciones."
            )
            .ask("¿Qué música quieres escuchar?")
            .response
        )


class FallbackIntentHandler(AbstractRequestHandler):
    def can_handle(self, handler_input: HandlerInput) -> bool:
        return is_intent_name("AMAZON.FallbackIntent")(handler_input)

    def handle(self, handler_input: HandlerInput) -> Response:
        return (
            handler_input.response_builder
            .speak("No logré captar la canción. Dime por ejemplo: pon Coldplay, o qué sigue.")
            .ask("¿Qué canción quieres escuchar?")
            .response
        )


class UserEventHandler(AbstractRequestHandler):
    """Maneja eventos táctiles y ciclo de vida APL del Echo Show."""

    def can_handle(self, handler_input: HandlerInput) -> bool:
        return is_request_type("Alexa.Presentation.APL.UserEvent")(handler_input)

    def handle(self, handler_input: HandlerInput) -> Response:
        device_id = get_device_id(handler_input)
        req = handler_input.request_envelope.request
        args = getattr(req, "arguments", []) or []
        action = args[0] if args else ""
        token = get_apl_context_token(handler_input)
        logger.info("APL_USER_EVENT action=%s token=%s args=%s", action, token, args[:3])

        if action in ("videoDocumentMounted", "mediaReady", "mediaStarted"):
            if action == "mediaStarted":
                playback_state.mark_apl_started(device_id, token)
            logger.info("APL_EVENT action=%s token=%s device=%s", action, token, device_id)
            return handler_input.response_builder.response

        if action == "mediaStartTimeout":
            decision = playback_state.claim_apl_start_retry(device_id, token)
            if decision != "retry":
                return handler_input.response_builder.response
            current = playback_state.get_current(device_id)
            curr_id = current[0]["id"] if current else None
            if curr_id:
                logger.warning("MusicView watchdog: enviando PlayMedia único token=%s track=%s", token, curr_id)
                cmd = PlayMediaCommand(
                    component_id="mainVideoPlayer",
                    source=[media_svc.public_url_for(curr_id, "mp4")],
                    audio_track=AudioTrack.foreground,
                    screen_lock=True,
                )
            else:
                logger.warning("MusicView watchdog: enviando ControlMedia(play) único token=%s", token)
                cmd = ControlMediaCommand(component_id="mainVideoPlayer", command="play")
            return handler_input.response_builder.add_directive(
                ExecuteCommandsDirective(
                    token=token,
                    commands=[cmd],
                )
            ).response

        if action == "mediaStalled":
            if playback_state.has_active_apl_video(device_id, token) and playback_state.claim_apl_start_retry(device_id, token) != "already_started":
                logger.warning("MusicView mediaStalled: intentando recuperar o avanzar token=%s", token)
                res = _advance_and_play(handler_input, device_id, use_apl=True)
                if res:
                    return res
            return handler_input.response_builder.response

        if action == "checkVideoReady":
            requested_id = args[1] if len(args) > 1 else None
            created_at = playback_state.get_pending_loading(device_id, token, requested_id)
            if created_at is None:
                return handler_input.response_builder.response

            if media_svc.is_media_cached(requested_id, "mp4"):
                current = playback_state.get_current(device_id)
                track = current[0] if (current and current[0]["id"] == requested_id) else {
                    "id": requested_id,
                    "title": "Música",
                    "channel": "YouTube",
                    "thumbnail": f"https://i.ytimg.com/vi/{requested_id}/hqdefault.jpg",
                }
                return _respond_apl_track(handler_input, device_id, track, allow_in_place=False)

            elapsed = time.monotonic() - created_at
            if media_svc.is_media_failed(requested_id, "mp4") or elapsed >= MEDIA_PREP_TIMEOUT:
                current = playback_state.get_current(device_id)
                track = current[0] if current else {
                    "id": requested_id,
                    "title": "Error de preparación",
                    "channel": "YouTube",
                    "thumbnail": f"https://i.ytimg.com/vi/{requested_id}/hqdefault.jpg",
                }
                fail_token = playback_state.register_apl_document(device_id, requested_id, is_loading=False)
                failed_doc = get_loading_apl_document(
                    requested_id, track["title"], track["channel"], track["thumbnail"], failed=True
                )
                return handler_input.response_builder.add_directive(
                    RenderDocumentDirective(token=fail_token, document=failed_doc)
                ).response

            return handler_input.response_builder.add_directive(
                ExecuteCommandsDirective(
                    token=token,
                    commands=[SendEventCommand(arguments=["checkVideoReady", requested_id], delay=1500)],
                )
            ).response

        if action == "mediaFailed":
            err_code = args[1] if len(args) > 1 else None
            current = playback_state.get_current(device_id)
            curr_id = current[0]["id"] if current else None
            logger.warning("MusicView mediaFailed: track=%s error=%s token=%s", curr_id, err_code, token)
            if curr_id and not media_svc.is_media_failed(curr_id, "mp4") and playback_state.increment_media_retry(device_id, curr_id) <= 1:
                return _respond_apl_track(handler_input, device_id, current[0], allow_in_place=False)
            res = _advance_and_play(handler_input, device_id, use_apl=True)
            if res:
                return res
            return (
                handler_input.response_builder
                .speak("La canción no pudo cargarse. Intenta con otra.")
                .ask("Dime qué canción quieres escuchar.")
                .response
            )

        if action == "nextTrack":
            res = _advance_and_play(handler_input, device_id, use_apl=True)
            if res:
                return res
            return handler_input.response_builder.speak("No hay más canciones en la cola.").ask("¿Qué canción pongo?").response

        if action == "prevTrack":
            prev = playback_state.step_previous(device_id, observed_offset_ms=0)
            if prev:
                return _respond_apl_track(handler_input, device_id, prev[0])
            return handler_input.response_builder.response

        if action in ("playSuggestion", "videoEnded"):
            target_id = args[1] if len(args) > 1 and args[1] else None
            target_title = args[2] if len(args) > 2 else ""
            target_channel = args[3] if len(args) > 3 else ""
            target_thumb = args[4] if len(args) > 4 else ""
            is_autoplay_end = action == "videoEnded"

            if target_id:
                resolved_thumb = target_thumb or f"https://i.ytimg.com/vi/{target_id}/hqdefault.jpg"
                selected = playback_state.select_track(
                    device_id,
                    video_id=target_id,
                    track_fallback={
                        "id": target_id,
                        "title": target_title or "Música",
                        "channel": target_channel or "YouTube",
                        "thumbnail": resolved_thumb,
                    },
                )
                if selected:
                    return _respond_apl_track(handler_input, device_id, selected[0], allow_in_place=is_autoplay_end)

            advanced = playback_state.advance_next(device_id)
            if not advanced:
                current = playback_state.get_current(device_id)
                if current:
                    _ensure_recommendations(device_id, current[0], limit=6)
                    advanced = playback_state.advance_next(device_id)
            if advanced:
                track, _ = advanced
                if playback_state.needs_more_tracks(device_id, threshold=2):
                    _refill_queue_async(device_id, track, for_apl=True)
                return _respond_apl_track(handler_input, device_id, track, allow_in_place=is_autoplay_end)
            return (
                handler_input.response_builder
                .speak("La canción ha terminado. ¿Qué tema quieres escuchar ahora?")
                .ask("Dime por ejemplo: pon Shakira.")
                .response
            )

        if action == "changeSong":
            return (
                handler_input.response_builder
                .speak("¿Qué canción quieres poner?")
                .ask("Dime el nombre del tema o del artista.")
                .response
            )

        return handler_input.response_builder.response


# --- AudioPlayer & PlaybackController (Respaldo para Echo sin pantalla) ---
class PlaybackStartedHandler(AbstractRequestHandler):
    def can_handle(self, handler_input: HandlerInput) -> bool:
        return is_request_type("AudioPlayer.PlaybackStarted")(handler_input)

    def handle(self, handler_input: HandlerInput) -> Response:
        device_id = get_device_id(handler_input)
        token = getattr(handler_input.request_envelope.request, "token", None)
        track = playback_state.record_started(device_id, token)
        if track:
            _refill_queue_async(device_id, track, for_apl=False)
        return handler_input.response_builder.response


class PlaybackNearlyFinishedHandler(AbstractRequestHandler):
    def can_handle(self, handler_input: HandlerInput) -> bool:
        return is_request_type("AudioPlayer.PlaybackNearlyFinished")(handler_input)

    def handle(self, handler_input: HandlerInput) -> Response:
        device_id = get_device_id(handler_input)
        req_token = getattr(handler_input.request_envelope.request, "token", None)
        if playback_state.needs_more_tracks(device_id, threshold=2):
            current = playback_state.get_current(device_id)
            if current:
                _ensure_recommendations(device_id, current[0], limit=6)

        enqueued = playback_state.prepare_enqueue_next(device_id, req_token)
        if not enqueued:
            return handler_input.response_builder.response

        next_track, next_token, expected_prev_token = enqueued
        media_svc.prebuffer_audio(next_track["id"], priority=0)
        return (
            handler_input.response_builder
            .add_directive(
                _build_play_directive(
                    track=next_track,
                    token=next_token,
                    play_behavior=PlayBehavior.ENQUEUE,
                    offset_ms=0,
                    expected_previous_token=expected_prev_token,
                )
            )
            .response
        )


class PlaybackFinishedHandler(AbstractRequestHandler):
    def can_handle(self, handler_input: HandlerInput) -> bool:
        return is_request_type("AudioPlayer.PlaybackFinished")(handler_input)

    def handle(self, handler_input: HandlerInput) -> Response:
        device_id = get_device_id(handler_input)
        token = getattr(handler_input.request_envelope.request, "token", None)
        playback_state.record_finished(device_id, token)
        return handler_input.response_builder.response


class PlaybackStoppedHandler(AbstractRequestHandler):
    def can_handle(self, handler_input: HandlerInput) -> bool:
        return is_request_type("AudioPlayer.PlaybackStopped")(handler_input)

    def handle(self, handler_input: HandlerInput) -> Response:
        device_id = get_device_id(handler_input)
        req = handler_input.request_envelope.request
        playback_state.record_stopped(
            device_id,
            getattr(req, "token", None),
            getattr(req, "offset_in_milliseconds", None),
        )
        return handler_input.response_builder.response


class PlaybackFailedHandler(AbstractRequestHandler):
    def can_handle(self, handler_input: HandlerInput) -> bool:
        return is_request_type("AudioPlayer.PlaybackFailed")(handler_input)

    def handle(self, handler_input: HandlerInput) -> Response:
        req = handler_input.request_envelope.request
        logger.warning(
            "AudioPlayer.PlaybackFailed: token=%s error=%s",
            getattr(req, "token", None),
            getattr(req, "error", None),
        )
        return handler_input.response_builder.response


class PlaybackControllerPlayHandler(AbstractRequestHandler):
    def can_handle(self, handler_input: HandlerInput) -> bool:
        return is_request_type("PlaybackController.PlayCommandIssued")(handler_input)

    def handle(self, handler_input: HandlerInput) -> Response:
        device_id = get_device_id(handler_input)
        _, observed_offset = get_audio_player_context(handler_input)
        resumed = playback_state.resume_current(device_id)
        if not resumed:
            return handler_input.response_builder.response
        track, token, saved_offset = resumed
        return _respond_audioplayer_track(
            handler_input,
            device_id,
            track,
            token,
            offset_ms=saved_offset if saved_offset > 0 else (observed_offset or 0),
            include_should_end_session=False,
        )


class PlaybackControllerPauseHandler(AbstractRequestHandler):
    def can_handle(self, handler_input: HandlerInput) -> bool:
        return is_request_type("PlaybackController.PauseCommandIssued")(handler_input)

    def handle(self, handler_input: HandlerInput) -> Response:
        device_id = get_device_id(handler_input)
        _, offset_ms = get_audio_player_context(handler_input)
        if offset_ms is not None:
            playback_state.set_offset(device_id, offset_ms)
        return handler_input.response_builder.add_directive(StopDirective()).response


class PlaybackControllerNextHandler(AbstractRequestHandler):
    def can_handle(self, handler_input: HandlerInput) -> bool:
        return is_request_type("PlaybackController.NextCommandIssued")(handler_input)

    def handle(self, handler_input: HandlerInput) -> Response:
        device_id = get_device_id(handler_input)
        res = _advance_and_play(handler_input, device_id, use_apl=False, include_should_end_session=False)
        return res or handler_input.response_builder.response


class PlaybackControllerPreviousHandler(AbstractRequestHandler):
    def can_handle(self, handler_input: HandlerInput) -> bool:
        return is_request_type("PlaybackController.PreviousCommandIssued")(handler_input)

    def handle(self, handler_input: HandlerInput) -> Response:
        device_id = get_device_id(handler_input)
        _, observed_offset = get_audio_player_context(handler_input)
        prev = playback_state.step_previous(device_id, observed_offset_ms=observed_offset)
        if not prev:
            return handler_input.response_builder.response
        track, token = prev
        return _respond_audioplayer_track(
            handler_input,
            device_id,
            track,
            token,
            include_should_end_session=False,
        )


class SessionEndedRequestHandler(AbstractRequestHandler):
    def can_handle(self, handler_input: HandlerInput) -> bool:
        return is_request_type("SessionEndedRequest")(handler_input)

    def handle(self, handler_input: HandlerInput) -> Response:
        req = handler_input.request_envelope.request
        device_id = get_device_id(handler_input)
        playback_state.clear_apl_document(device_id)
        logger.info("SessionEndedRequest: reason=%s, error=%s",
                    getattr(req, "reason", None), getattr(req, "error", None))
        return handler_input.response_builder.response


class SystemExceptionEncounteredHandler(AbstractRequestHandler):
    def can_handle(self, handler_input: HandlerInput) -> bool:
        return is_request_type("System.ExceptionEncountered")(handler_input)

    def handle(self, handler_input: HandlerInput) -> Response:
        req = handler_input.request_envelope.request
        logger.warning("System.ExceptionEncountered recibido de Alexa: %s", getattr(req, "error", None))
        return handler_input.response_builder.response


class CatchAllExceptionHandler(AbstractExceptionHandler):
    def can_handle(self, handler_input: HandlerInput, exception: Exception) -> bool:
        return True

    def handle(self, handler_input: HandlerInput, exception: Exception) -> Response:
        logger.error("Excepción capturada: %s", exception, exc_info=True)
        req = getattr(getattr(handler_input, "request_envelope", None), "request", None)
        req_type = getattr(req, "object_type", "") or ""
        if req_type.startswith(("AudioPlayer.", "PlaybackController.")):
            return handler_input.response_builder.response
        return (
            handler_input.response_builder
            .speak("Ocurrió un error al procesar tu solicitud. Por favor intenta de nuevo.")
            .response
        )
