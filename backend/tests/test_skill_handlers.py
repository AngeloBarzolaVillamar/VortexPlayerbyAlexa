import importlib
import sys
import types
import unittest
from unittest.mock import MagicMock, patch


class Directive:
    def __init__(self, **kwargs):
        self.__dict__.update(kwargs)


class FakeResponseBuilder:
    def __init__(self):
        self.directives = []
        self.speech = None
        self.reprompt = None
        self.should_end_session = None

    def speak(self, value):
        self.speech = value
        return self

    def ask(self, value):
        self.reprompt = value
        return self

    def add_directive(self, directive):
        self.directives.append(directive)
        return self

    def set_should_end_session(self, value):
        self.should_end_session = value
        return self

    @property
    def response(self):
        return self


def load_skill_handlers_with_fake_sdk():
    modules = {}

    def register(name, **attributes):
        mod = types.ModuleType(name)
        mod.__dict__.update(attributes)
        modules[name] = mod

    class EmptyBase:
        pass

    register("ask_sdk_core")
    register("ask_sdk_core.dispatch_components", AbstractRequestHandler=EmptyBase, AbstractExceptionHandler=EmptyBase)
    register("ask_sdk_core.handler_input", HandlerInput=object)
    register(
        "ask_sdk_core.utils",
        is_request_type=lambda expected: lambda hi: getattr(hi.request_envelope.request, "object_type", None) == expected,
        is_intent_name=lambda expected: lambda hi: getattr(getattr(hi.request_envelope.request, "intent", None), "name", None) == expected,
    )
    register("ask_sdk_model", Response=object)
    register("ask_sdk_model.interfaces")
    register("ask_sdk_model.interfaces.alexa")
    register("ask_sdk_model.interfaces.alexa.presentation")
    register(
        "ask_sdk_model.interfaces.alexa.presentation.apl",
        AudioTrack=types.SimpleNamespace(foreground="foreground", background="background", none="none"),
        RenderDocumentDirective=Directive,
        ExecuteCommandsDirective=Directive,
        ControlMediaCommand=Directive,
        PlayMediaCommand=Directive,
        SetValueCommand=Directive,
        SendEventCommand=Directive,
    )
    register(
        "ask_sdk_model.interfaces.audioplayer",
        PlayDirective=Directive,
        PlayBehavior=types.SimpleNamespace(REPLACE_ALL="REPLACE_ALL", ENQUEUE="ENQUEUE"),
        AudioItem=Directive,
        Stream=Directive,
        AudioItemMetadata=Directive,
        StopDirective=Directive,
    )
    register("ask_sdk_model.interfaces.display", Image=Directive, ImageInstance=Directive)
    if "yt_dlp" not in sys.modules:
        yt = types.ModuleType("yt_dlp")
        yt.YoutubeDL = MagicMock()
        modules["yt_dlp"] = yt
    if "dotenv" not in sys.modules:
        dt = types.ModuleType("dotenv")
        dt.load_dotenv = lambda: None
        modules["dotenv"] = dt
    if "requests" not in sys.modules:
        rq = types.ModuleType("requests")
        rq.head = MagicMock()
        modules["requests"] = rq

    with patch.dict(sys.modules, modules):
        if "app.skill_handlers" in sys.modules:
            return importlib.reload(sys.modules["app.skill_handlers"])
        return importlib.import_module("app.skill_handlers")


def make_handler_input(
    *,
    object_type="IntentRequest",
    intent_name=None,
    query=None,
    slots=None,
    device_id="echo_show_5",
    has_apl=True,
    apl_token=None,
    arguments=None,
    req_token=None,
    req_offset=None,
    ap_token=None,
    ap_offset=None,
):
    merged_slots = dict(slots or {})
    if query is not None:
        merged_slots["query"] = query
    slot_objs = {k: types.SimpleNamespace(value=v) for k, v in merged_slots.items()}
    intent = types.SimpleNamespace(name=intent_name, slots=slot_objs) if intent_name else None
    request = types.SimpleNamespace(
        object_type=object_type,
        intent=intent,
        token=req_token,
        arguments=arguments or [],
        offset_in_milliseconds=req_offset,
        error=None,
        reason=None,
    )
    supported = types.SimpleNamespace(
        alexa_presentation_apl=object() if has_apl else None,
        audio_player=object(),
    )
    ctx = types.SimpleNamespace(
        system=types.SimpleNamespace(
            device=types.SimpleNamespace(device_id=device_id, supported_interfaces=supported),
            user=types.SimpleNamespace(user_id="user_1"),
        ),
        alexa_presentation_apl=types.SimpleNamespace(token=apl_token) if apl_token else None,
        audio_player=types.SimpleNamespace(token=ap_token, offset_in_milliseconds=ap_offset),
    )
    envelope = types.SimpleNamespace(request=request, context=ctx)
    return types.SimpleNamespace(response_builder=FakeResponseBuilder(), request_envelope=envelope)


class MusicViewSkillHandlersTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.skill = load_skill_handlers_with_fake_sdk()

    def setUp(self):
        self.skill.playback_state = self.skill.PlaybackStateManager()
        self.media = MagicMock()
        self.media.public_url_for.side_effect = lambda vid, ext="mp4": f"https://alexa.example.com/media/{vid}.{ext}"
        self.media.resolve_best_thumbnail.side_effect = lambda vid, url=None: url or f"https://i.ytimg.com/vi/{vid}/hq720.jpg"
        self.media.is_media_cached.return_value = True
        self.media.is_media_failed.return_value = False
        self.media.wait_for_media.return_value = True
        self.media.wait_for_audio.return_value = True
        self.media.search_video.return_value = {
            "id": "track000001",
            "title": "Coldplay - Yellow",
            "channel": "Coldplay",
            "thumbnail": "https://i.ytimg.com/vi/track000001/hq720.jpg",
            "suggestions": [],
        }
        self.media.get_related_suggestions.return_value = [
            {"id": "track000002", "title": "Coldplay - Viva La Vida", "channel": "Coldplay", "thumbnail": "https://img/2.jpg"},
            {"id": "track000003", "title": "Keane - Somewhere Only We Know", "channel": "Keane", "thumbnail": "https://img/3.jpg"},
            {"id": "track000004", "title": "Oasis - Wonderwall", "channel": "Oasis", "thumbnail": "https://img/4.jpg"},
        ]
        self.patcher = patch.object(self.skill, "media_svc", self.media)
        self.patcher.start()
        self.addCleanup(self.patcher.stop)

    def test_echo_show_renders_minimalist_apl_when_ready_and_updates_in_place_only_on_video_ended(self):
        res1 = self.skill.PlayMusicIntentHandler().handle(
            make_handler_input(intent_name="PlayVideoIntent", query="Coldplay", has_apl=True)
        )
        self.assertEqual(len(res1.directives), 1)
        self.assertTrue(hasattr(res1.directives[0], "document"))
        doc = res1.directives[0].document
        self.assertNotIn("import", doc)
        token1 = res1.directives[0].token

        # NextIntent con reproductor activo desmonta primero vía loadingRoot (500ms) antes del nuevo Video
        res2 = self.skill.NextIntentHandler().handle(
            make_handler_input(intent_name="AMAZON.NextIntent", has_apl=True, apl_token=token1)
        )
        self.assertEqual(len(res2.directives), 1)
        self.assertEqual(res2.directives[0].document["mainTemplate"]["items"][0]["id"], "loadingRoot")
        self.assertEqual(res2.directives[0].document["mainTemplate"]["items"][0]["onMount"][0]["delay"], 500)
        bridge_token = res2.directives[0].token

        res2_ready = self.skill.UserEventHandler().handle(
            make_handler_input(
                object_type="Alexa.Presentation.APL.UserEvent",
                req_token=bridge_token,
                apl_token=bridge_token,
                arguments=["checkVideoReady", "track000002"],
            )
        )
        self.assertEqual(res2_ready.directives[0].document["mainTemplate"]["items"][0]["id"], "rootContainer")
        token2 = res2_ready.directives[0].token

        # videoEnded cacheado sí actualiza en sitio con ExecuteCommands
        res3 = self.skill.UserEventHandler().handle(
            make_handler_input(
                object_type="Alexa.Presentation.APL.UserEvent",
                req_token=token2,
                apl_token=token2,
                arguments=["videoEnded", "track000003", "Keane - Somewhere Only We Know", "Keane"],
            )
        )
        self.assertEqual(len(res3.directives), 1)
        self.assertTrue(hasattr(res3.directives[0], "commands"))
        self.assertEqual(res3.directives[0].token, token2)

    def test_echo_show_renders_loading_and_transitions_when_mp4_ready(self):
        self.media.is_media_cached.return_value = False
        res1 = self.skill.PlayMusicIntentHandler().handle(
            make_handler_input(intent_name="PlayAudioIntent", query="Coldplay", has_apl=True)
        )
        self.assertEqual(res1.directives[0].document["mainTemplate"]["items"][0]["id"], "loadingRoot")
        loading_token = res1.directives[0].token

        self.media.is_media_cached.return_value = True
        res2 = self.skill.UserEventHandler().handle(
            make_handler_input(
                object_type="Alexa.Presentation.APL.UserEvent",
                req_token=loading_token,
                arguments=["checkVideoReady", "track000001"],
            )
        )
        self.assertEqual(res2.directives[0].document["mainTemplate"]["items"][0]["id"], "rootContainer")

    def test_whats_up_next_and_select_recommendation_by_voice(self):
        res1 = self.skill.PlayMusicIntentHandler().handle(
            make_handler_input(intent_name="PlayVideoIntent", query="Coldplay", has_apl=True)
        )
        token1 = res1.directives[0].token

        whats_res = self.skill.WhatsUpNextIntentHandler().handle(
            make_handler_input(intent_name="WhatsUpNextIntent", has_apl=True, apl_token=token1)
        )
        self.assertIn("Viva La Vida", whats_res.speech)
        self.assertIn("Somewhere Only We Know", whats_res.speech)
        self.assertEqual(len(whats_res.directives), 0)

        pick_res = self.skill.SelectRecommendationIntentHandler().handle(
            make_handler_input(intent_name="SelectRecommendationIntent", slots={"number": "2"}, has_apl=True, apl_token=token1)
        )
        self.assertEqual(pick_res.directives[0].document["mainTemplate"]["items"][0]["id"], "loadingRoot")
        pick_bridge_tok = pick_res.directives[0].token
        pick_final = self.skill.UserEventHandler().handle(
            make_handler_input(
                object_type="Alexa.Presentation.APL.UserEvent",
                req_token=pick_bridge_tok,
                apl_token=pick_bridge_tok,
                arguments=["checkVideoReady", "track000003"],
            )
        )
        binds = {b["name"]: b["value"] for b in pick_final.directives[0].document["mainTemplate"]["items"][0]["bind"]}
        self.assertEqual(binds["currentTitle"], "Keane - Somewhere Only We Know")

    def test_echo_dot_fallback_uses_audioplayer_and_playback_controller(self):
        res1 = self.skill.PlayMusicIntentHandler().handle(
            make_handler_input(intent_name="PlayAudioIntent", query="Coldplay", has_apl=False)
        )
        self.assertEqual(res1.directives[0].play_behavior, "REPLACE_ALL")
        self.assertEqual(res1.directives[0].audio_item.stream.url, "https://alexa.example.com/media/track000001.m4a")
        self.assertTrue(res1.should_end_session)

        next_btn = self.skill.PlaybackControllerNextHandler().handle(
            make_handler_input(object_type="PlaybackController.NextCommandIssued", has_apl=False)
        )
        self.assertEqual(next_btn.directives[0].audio_item.stream.url, "https://alexa.example.com/media/track000002.m4a")
        self.assertIsNone(next_btn.speech)
        self.assertIsNone(next_btn.should_end_session)

    def test_apl_pause_does_not_mix_audioplayer_and_media_failed_uses_render_document(self):
        play_res = self.skill.PlayMusicIntentHandler().handle(
            make_handler_input(intent_name="PlayVideoIntent", query="Coldplay", has_apl=True)
        )
        token1 = play_res.directives[0].token

        pause_res = self.skill.PauseIntentHandler().handle(
            make_handler_input(intent_name="AMAZON.PauseIntent", has_apl=True, apl_token=token1)
        )
        self.assertEqual(len(pause_res.directives), 1)
        self.assertTrue(hasattr(pause_res.directives[0], "commands"))

        retry_res = self.skill.UserEventHandler().handle(
            make_handler_input(
                object_type="Alexa.Presentation.APL.UserEvent",
                req_token=token1,
                apl_token=token1,
                arguments=["mediaFailed", "404"],
            )
        )
        self.assertEqual(len(retry_res.directives), 1)
        self.assertEqual(retry_res.directives[0].document["mainTemplate"]["items"][0]["id"], "loadingRoot")

        retry_ready = self.skill.UserEventHandler().handle(
            make_handler_input(
                object_type="Alexa.Presentation.APL.UserEvent",
                req_token=retry_res.directives[0].token,
                apl_token=retry_res.directives[0].token,
                arguments=["checkVideoReady", "track000001"],
            )
        )
        retry_tok = retry_ready.directives[0].token

        fallback_res = self.skill.UserEventHandler().handle(
            make_handler_input(
                object_type="Alexa.Presentation.APL.UserEvent",
                req_token=retry_tok,
                apl_token=retry_tok,
                arguments=["mediaFailed", "404"],
            )
        )
        self.assertEqual(fallback_res.directives[0].document["mainTemplate"]["items"][0]["id"], "loadingRoot")
        fallback_ready = self.skill.UserEventHandler().handle(
            make_handler_input(
                object_type="Alexa.Presentation.APL.UserEvent",
                req_token=fallback_res.directives[0].token,
                apl_token=fallback_res.directives[0].token,
                arguments=["checkVideoReady", "track000002"],
            )
        )
        binds = {b["name"]: b["value"] for b in fallback_ready.directives[0].document["mainTemplate"]["items"][0]["bind"]}
        self.assertEqual(binds["currentTitle"], "Coldplay - Viva La Vida")

        tok_active = fallback_ready.directives[0].token
        timeout_res = self.skill.UserEventHandler().handle(
            make_handler_input(
                object_type="Alexa.Presentation.APL.UserEvent",
                req_token=tok_active,
                apl_token=tok_active,
                arguments=["mediaStartTimeout"],
            )
        )
        self.assertEqual(len(timeout_res.directives), 1)
        self.assertEqual(timeout_res.directives[0].commands[0].audio_track, "foreground")
        self.assertIn("track000002.mp4", timeout_res.directives[0].commands[0].source[0])


if __name__ == "__main__":
    unittest.main()
