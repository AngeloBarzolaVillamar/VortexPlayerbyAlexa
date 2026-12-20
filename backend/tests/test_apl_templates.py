import json
import unittest

from app.apl_templates import get_loading_apl_document, get_music_apl_document


class AplTemplatesTests(unittest.TestCase):
    def test_minimalist_player_has_no_alexa_layouts_and_shares_single_poster(self):
        doc = get_music_apl_document(
            video_url="https://alexa.example.com/media/abc12345678.mp4",
            title="Yellow",
            channel="Coldplay",
            thumbnail_url="https://i.ytimg.com/vi/abc12345678/maxresdefault.jpg",
            suggestions=[
                {"id": "s1", "title": "Viva La Vida", "channel": "Coldplay", "thumbnail": "https://img/1.jpg"},
                {"id": "s2", "title": "Clocks", "channel": "Coldplay", "thumbnail": "https://img/2.jpg"},
                {"id": "s3", "title": "Fix You", "channel": "Coldplay", "thumbnail": "https://img/3.jpg"},
            ],
        )
        self.assertEqual(doc["version"], "2023.1")
        self.assertNotIn("settings", doc)
        self.assertNotIn("import", doc)
        raw = json.dumps(doc)
        self.assertNotIn("alexa-layouts", raw)
        self.assertNotIn("backdropPoster", raw)
        self.assertNotIn("ThumbImg", raw)
        self.assertIn("mainVideoPlayer", raw)
        self.assertIn("seekTo", raw)
        self.assertNotIn("controlsAutoHide", raw)
        self.assertNotIn("tapToToggleControls", raw)
        self.assertNotIn("controlsVisible", raw)
        self.assertIn("suggCard0", raw)
        self.assertIn("suggCard1", raw)
        self.assertIn("suggCard2", raw)

        root = doc["mainTemplate"]["items"][0]
        video_comp = next(item for item in root["items"] if item.get("id") == "mainVideoPlayer")
        self.assertEqual(video_comp["source"], ["https://alexa.example.com/media/abc12345678.mp4"])
        self.assertEqual(video_comp["audioTrack"], "foreground")
        self.assertTrue(video_comp["autoplay"])
        self.assertTrue(video_comp["screenLock"])
        self.assertEqual(video_comp["onTrackReady"][0]["sequencer"], "videoReadyDiagnostic")
        self.assertEqual(video_comp["onTrackFail"][0]["sequencer"], "videoFailDiagnostic")

        solid_bg = next(item for item in root["items"] if item.get("id") == "solidBackdrop")
        self.assertEqual(solid_bg["backgroundColor"], "${backdropColor}")
        vignette = next(item for item in root["items"] if item.get("id") == "backdropVignette")
        self.assertEqual(vignette["background"]["type"], "linear")
        idx_vig = root["items"].index(vignette)
        idx_vid = root["items"].index(video_comp)
        self.assertGreater(idx_vid, idx_vig)
        self.assertIn("mediaStalled", raw)
        cover = next(item for item in root["items"] if item.get("id") == "thumbnailPoster")
        self.assertEqual(cover["source"], "${currentPoster}")
        self.assertNotIn("Blur", raw)
        for key in ("iconPrev", "iconNext", "iconPlay", "iconPause", "iconMic"):
            self.assertIn(key, doc["graphics"])

        info_col = next(item for item in root["items"] if item.get("id") == "infoAndControls")
        transport = next(item for item in info_col["items"] if item.get("id") == "transportRow")
        self.assertNotIn("display", transport)
        for btn in transport["items"]:
            center_container = btn["item"]["item"]
            self.assertEqual(center_container["type"], "Container")
            self.assertEqual(center_container["justifyContent"], "center")
            self.assertEqual(center_container["alignItems"], "center")
            self.assertEqual(center_container["item"]["align"], "center")
            if btn["id"] in ("btnPrevious", "btnNext"):
                pause_cmd = btn["onPress"][1]
                send_cmd = btn["onPress"][2]
                self.assertEqual(pause_cmd["when"], "${!videoPaused}")
                self.assertEqual(send_cmd["delay"], 250)

    def test_loading_document_has_no_video_and_polls_check_video_ready(self):
        doc = get_loading_apl_document(
            video_id="abc12345678",
            title="Yellow",
            channel="Coldplay",
            thumbnail_url="https://i.ytimg.com/vi/abc12345678/maxresdefault.jpg",
        )
        self.assertEqual(doc["version"], "2023.1")
        self.assertNotIn("import", doc)
        self.assertIn("iconSpinner", doc["graphics"])
        raw = json.dumps(doc)
        self.assertNotIn('"type": "Video"', raw)
        self.assertIn("checkVideoReady", raw)
        self.assertIn("loadingSpinner", raw)
        self.assertIn("AnimateItem", raw)


if __name__ == "__main__":
    unittest.main()
