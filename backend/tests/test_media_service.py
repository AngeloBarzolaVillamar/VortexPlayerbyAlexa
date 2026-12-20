import importlib
import json
import os
import sys
import tempfile
import types
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch


def _import_media_service():
    stubs = {}
    if "yt_dlp" not in sys.modules:
        stubs["yt_dlp"] = types.ModuleType("yt_dlp")
        stubs["yt_dlp"].YoutubeDL = MagicMock()
    if "dotenv" not in sys.modules:
        dotenv_mod = types.ModuleType("dotenv")
        dotenv_mod.load_dotenv = lambda: None
        stubs["dotenv"] = dotenv_mod
    if "requests" not in sys.modules:
        req_mod = types.ModuleType("requests")
        req_mod.head = MagicMock()
        stubs["requests"] = req_mod
    with patch.dict(sys.modules, stubs):
        if "app.media_service" in sys.modules:
            return importlib.reload(sys.modules["app.media_service"])
        return importlib.import_module("app.media_service")


class MediaServiceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ms_mod = _import_media_service()

    def test_get_related_suggestions_uses_rd_mix_and_deduplicates_titles(self):
        ms = self.ms_mod.MediaService()
        rd_entries = [
            {"id": "vidcurrent1", "title": "Maluma - Felices los 4 (Official Video)", "channel": "Maluma"},
            {"id": "viddup00001", "title": "Maluma - Felices los 4 (Lyrics)", "channel": "Lyrics"},
            {"id": "vidnext0001", "title": "Ozuna - En La Intimidad", "channel": "Ozuna"},
            {"id": "vidnext0002", "title": "Maluma - Borro Cassette", "channel": "Maluma"},
            {"id": "vidnext0003", "title": "Maluma - Mala Mía", "channel": "Maluma"},
            {"id": "vidnext0004", "title": "Maluma - Hawái", "channel": "Maluma"},
            {"id": "vidnext0005", "title": "Romeo Santos - Centavito", "channel": "Romeo Santos"},
        ]

        mock_ydl_cls = MagicMock()
        mock_instance = MagicMock()
        mock_instance.extract_info.return_value = {"entries": rd_entries}
        mock_ydl_cls.return_value.__enter__.return_value = mock_instance

        with patch.object(self.ms_mod.yt_dlp, "YoutubeDL", mock_ydl_cls):
            results = ms.get_related_suggestions(
                current_video_id="vidcurrent1",
                title="Maluma - Felices los 4",
                channel="Maluma",
                limit=4,
            )

        called_url = mock_instance.extract_info.call_args.args[0]
        self.assertIn("list=RDvidcurrent1", called_url)
        ids = [r["id"] for r in results]
        self.assertNotIn("vidcurrent1", ids)
        self.assertNotIn("viddup00001", ids)
        self.assertIn("vidnext0001", ids)
        self.assertIn("vidnext0005", ids)  # Limite por artista deja espacio a Romeo Santos

    def test_get_related_suggestions_falls_back_when_rd_empty(self):
        ms = self.ms_mod.MediaService()
        fallback_entries = [
            {"id": "fb000000001", "title": "Coldplay - Clocks", "channel": "Coldplay"},
            {"id": "fb000000002", "title": "Coldplay - Paradise", "channel": "Coldplay"},
        ]

        def side_effect(target, download=False):
            if "list=RD" in target:
                raise RuntimeError("No mix")
            return {"entries": fallback_entries}

        mock_ydl_cls = MagicMock()
        mock_ydl_cls.return_value.__enter__.return_value.extract_info.side_effect = side_effect

        with patch.object(self.ms_mod.yt_dlp, "YoutubeDL", mock_ydl_cls):
            results = ms.get_related_suggestions(
                current_video_id="seed0000001",
                title="Coldplay - Yellow",
                channel="Coldplay",
                limit=2,
            )

        self.assertEqual([r["id"] for r in results], ["fb000000001", "fb000000002"])

    def test_prepare_apl_track_wraps_m4a_with_static_h264(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            ms = self.ms_mod.MediaService()
            video_id = "abc12345678"
            m4a_path = os.path.join(tmpdir, f"{video_id}.m4a")
            tpl_path = os.path.join(tmpdir, "tpl_24fps.mp4")
            with open(m4a_path, "wb") as f:
                f.write(b"a" * 20000)

            calls = []

            def fake_run(cmd, **kwargs):
                calls.append(cmd)
                out_path = cmd[-1]
                with open(out_path, "wb") as f:
                    f.write(b"v" * 60000)
                return SimpleNamespace(returncode=0)

            with (
                patch.object(self.ms_mod, "CACHE_DIR", tmpdir),
                patch.object(self.ms_mod, "BLACK_24FPS_TEMPLATE_PATH", tpl_path),
                patch("subprocess.run", side_effect=fake_run),
                patch.object(ms, "_probe_video", return_value={
                    "video": {
                        "codec_name": "h264", "width": 320, "height": 180,
                        "pix_fmt": "yuv420p", "color_space": "bt709",
                        "color_primaries": "bt709", "r_frame_rate": "24/1",
                    },
                    "audio": {"codec_name": "aac"},
                    "format": {"format_name": "mp4"},
                }),
                patch.object(self.ms_mod, "schedule_cache_prune"),
            ):
                url = ms.prepare_apl_track(video_id)

            self.assertEqual(url, f"{ms.public_url_for(video_id, 'mp4')}")
            self.assertIn(f"/{video_id}.mp4", url)
            self.assertTrue(os.path.isfile(os.path.join(tmpdir, f"{video_id}.mp4")))
            self.assertEqual(len(calls), 2)
            self.assertIn("color=c=black:s=320x180:r=24:d=2", calls[0])
            self.assertIn("stillimage", calls[0])
            self.assertIn("bt709", calls[0])
            self.assertIn("-stream_loop", calls[1])
            self.assertIn("copy", calls[1])

    def test_compatible_video_rejects_1fps_and_accepts_24fps(self):
        base = {
            "video": {
                "codec_name": "h264", "width": 640, "height": 360,
                "pix_fmt": "yuv420p", "color_space": "bt709",
                "color_primaries": "bt709", "r_frame_rate": "1/1",
            },
            "audio": {"codec_name": "aac"},
            "format": {"format_name": "mp4"},
        }
        self.assertFalse(self.ms_mod.MediaService._compatible_video(base))
        base["video"]["r_frame_rate"] = "24/1"
        self.assertTrue(self.ms_mod.MediaService._compatible_video(base))

    def test_rgb_to_backdrop_hex_darkens_vivid_and_neutral_covers(self):
        vivid_red = bytes([240, 35, 45] * 16)
        hex_red = self.ms_mod.MediaService._rgb_to_backdrop_hex(vivid_red)
        self.assertRegex(hex_red, r"^#[0-9A-F]{6}$")
        r = int(hex_red[1:3], 16)
        g = int(hex_red[3:5], 16)
        self.assertGreater(r, g)
        self.assertLess(r, 140)

        neutral_gray = bytes([180, 180, 180] * 16)
        self.assertEqual(self.ms_mod.MediaService._rgb_to_backdrop_hex(neutral_gray), "#172030")

    def test_resolve_best_thumbnail_rejects_small_placeholder(self):
        ms = self.ms_mod.MediaService()

        def fake_head(url, **kwargs):
            if "maxresdefault" in url:
                return SimpleNamespace(status_code=404, headers={})
            return SimpleNamespace(status_code=200, headers={"Content-Length": "48000"})

        with patch.object(self.ms_mod.requests, "head", side_effect=fake_head):
            resolved = ms.resolve_best_thumbnail("abc12345678", "https://i.ytimg.com/vi/abc12345678/hqdefault.jpg")

        self.assertEqual(resolved, "https://i.ytimg.com/vi/abc12345678/hq720.jpg")

    def test_default_player_client_avoids_buggy_web_only_client(self):
        ms = self.ms_mod.MediaService()
        self.assertEqual(ms.ydl_opts_base["extractor_args"]["youtube"]["player_client"], ["default"])


if __name__ == "__main__":
    unittest.main()
