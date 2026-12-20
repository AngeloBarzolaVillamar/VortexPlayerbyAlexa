import unittest

from app.query_optimizer import (
    build_search_query,
    clean_voice_query,
    normalize_thumbnail_url,
    normalize_track_title,
    pick_best_thumbnail,
    rank_search_candidates,
)


class QueryOptimizerTests(unittest.TestCase):
    def test_clean_voice_query_removes_prefixes_and_suffixes(self):
        self.assertEqual(clean_voice_query("pon la cancion de cold water por favor"), "cold water")
        self.assertEqual(clean_voice_query("reproduce el video de bohemian rhapsody en youtube"), "bohemian rhapsody")
        self.assertEqual(clean_voice_query("quiero escuchar dile a el"), "dile a el")
        self.assertEqual(clean_voice_query("la de shakira"), "shakira")
        self.assertEqual(clean_voice_query("el tema despacito"), "despacito")
        self.assertEqual(clean_voice_query("algo de coldplay"), "coldplay")
        self.assertEqual(clean_voice_query("toca a bad bunny"), "bad bunny")
        self.assertEqual(clean_voice_query("reprodúceme cold water"), "cold water")

    def test_build_search_query_preserves_clean_query(self):
        self.assertEqual(build_search_query("cold water", mode="audio"), "cold water")

    def test_normalize_thumbnail_url_forces_https_and_rejects_webp(self):
        self.assertEqual(
            normalize_thumbnail_url("http://i.ytimg.com/vi/abc12345678/hqdefault.jpg", "abc12345678"),
            "https://i.ytimg.com/vi/abc12345678/hqdefault.jpg",
        )
        self.assertEqual(
            normalize_thumbnail_url("https://i.ytimg.com/vi_webp/abc12345678/maxresdefault.webp", "abc12345678"),
            "https://i.ytimg.com/vi/abc12345678/hqdefault.jpg",
        )
        self.assertEqual(
            normalize_thumbnail_url("https://i.ytimg.com/vi/abc12345678/hqdefault.jpg?sqp=-oaymwEc&rs=ABC", "abc12345678"),
            "https://i.ytimg.com/vi/abc12345678/hqdefault.jpg",
        )

    def test_pick_best_thumbnail_prefers_16_9_hd_or_square_over_4_3(self):
        entry = {
            "thumbnails": [
                {"url": "https://i.ytimg.com/vi/abc12345678/hqdefault.jpg", "width": 480, "height": 360},
                {"url": "https://i.ytimg.com/vi/abc12345678/maxresdefault.webp", "width": 1280, "height": 720},
                {"url": "https://i.ytimg.com/vi/abc12345678/hq720.jpg", "width": 1280, "height": 720},
            ]
        }
        self.assertEqual(
            pick_best_thumbnail(entry, "abc12345678"),
            "https://i.ytimg.com/vi/abc12345678/hq720.jpg",
        )

    def test_normalize_track_title_strips_official_tags(self):
        self.assertEqual(
            normalize_track_title("Maluma - Felices los 4 (Official Video) [Lyrics]"),
            "maluma felices los 4",
        )

    def test_rank_search_candidates_avoids_polluting_suggestions_with_duplicates(self):
        candidates = [
            {"id": "11111111111", "title": "Cold Water Shorts", "duration": 20, "uploader": "Random"},
            {"id": "33333333333", "title": "Major Lazer - Cold Water (Official Video)", "duration": 190, "uploader": "Major Lazer"},
            {"id": "44444444444", "title": "Major Lazer - Cold Water (Lyric Video)", "duration": 190, "uploader": "Fan"},
        ]

        best = rank_search_candidates(candidates, "cold water", mode="audio")
        self.assertIsNotNone(best)
        self.assertEqual(best["id"], "33333333333")
        self.assertEqual(best["suggestions"], [])


if __name__ == "__main__":
    unittest.main()
