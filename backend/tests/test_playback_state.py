import unittest

from app.playback_state import PlaybackStateManager


class PlaybackStateTests(unittest.TestCase):
    def setUp(self):
        self.mgr = PlaybackStateManager()
        self.t1 = {"id": "track000001", "title": "Song 1", "channel": "Artist", "thumbnail": "https://img/1.jpg"}
        self.t2 = {"id": "track000002", "title": "Song 2", "channel": "Artist", "thumbnail": "https://img/2.jpg"}
        self.t3 = {"id": "track000003", "title": "Song 3", "channel": "Artist", "thumbnail": "https://img/3.jpg"}

    def test_devices_are_isolated(self):
        self.mgr.start_queue("echo_salon", self.t1, [self.t2])
        self.mgr.start_queue("echo_cuarto", self.t3, [])
        self.assertEqual(self.mgr.get_current("echo_salon")[0]["id"], "track000001")
        self.assertEqual(self.mgr.get_current("echo_cuarto")[0]["id"], "track000003")

    def test_select_track_by_upcoming_index_and_fallback(self):
        self.mgr.start_queue("dev1", self.t1, [self.t2, self.t3])
        upcoming = self.mgr.get_upcoming("dev1", limit=3)
        self.assertEqual([t["id"] for t in upcoming], ["track000002", "track000003"])

        selected = self.mgr.select_track("dev1", upcoming_index=1)
        self.assertIsNotNone(selected)
        self.assertEqual(selected[0]["id"], "track000003")

        custom = self.mgr.select_track(
            "dev1",
            video_id="track999999",
            track_fallback={"id": "track999999", "title": "Manual", "channel": "Custom"},
        )
        self.assertEqual(custom[0]["id"], "track999999")

    def test_apl_in_place_requires_matching_mounted_player_token(self):
        loading_token = self.mgr.register_apl_document("dev1", "track000001", is_loading=True)
        self.assertIsNone(self.mgr.can_update_apl_in_place("dev1", loading_token))

        player_token = self.mgr.register_apl_document("dev1", "track000001", is_loading=False)
        self.assertEqual(self.mgr.can_update_apl_in_place("dev1", player_token), player_token)
        self.assertIsNone(self.mgr.can_update_apl_in_place("dev1", None))
        self.assertIsNone(self.mgr.can_update_apl_in_place("dev1", "stale_token"))

    def test_record_started_ignores_stale_tokens(self):
        _, token1 = self.mgr.start_queue("dev1", self.t1, [self.t2])
        _, token2 = self.mgr.advance_next("dev1")
        self.assertIsNone(self.mgr.record_started("dev1", token1))
        self.assertEqual(self.mgr.record_started("dev1", token2)["id"], "track000002")

    def test_enqueue_and_previous_navigation(self):
        _, token1 = self.mgr.start_queue("dev1", self.t1, [self.t2, self.t3])
        next_track, token2, prev_token = self.mgr.prepare_enqueue_next("dev1", token1)
        self.assertEqual(next_track["id"], "track000002")
        self.assertEqual(prev_token, token1)
        self.assertIsNone(self.mgr.prepare_enqueue_next("dev1", token1))

        self.mgr.record_started("dev1", token2)
        track, _ = self.mgr.step_previous("dev1", observed_offset_ms=2000)
        self.assertEqual(track["id"], "track000001")


if __name__ == "__main__":
    unittest.main()
