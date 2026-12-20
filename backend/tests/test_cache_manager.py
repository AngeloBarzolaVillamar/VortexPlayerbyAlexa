import importlib
import os
import sys
import tempfile
import time
import types
import unittest
from unittest.mock import patch


def _import_cache_manager():
    stubs = {}
    if "dotenv" not in sys.modules:
        dt = types.ModuleType("dotenv")
        dt.load_dotenv = lambda: None
        stubs["dotenv"] = dt
    with patch.dict(sys.modules, stubs):
        if "app.cache_manager" in sys.modules:
            return importlib.reload(sys.modules["app.cache_manager"])
        return importlib.import_module("app.cache_manager")


class CacheManagerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cm = _import_cache_manager()

    def test_touch_file_updates_atime_without_breaking_mtime(self):
        with tempfile.NamedTemporaryFile(delete=False) as f:
            f.write(b"test data")
            temp_path = f.name

        try:
            past = time.time() - 3600
            os.utime(temp_path, (past, past))
            old_stat = os.stat(temp_path)
            self.cm.touch_file(temp_path)
            new_stat = os.stat(temp_path)
            self.assertGreater(new_stat.st_atime, old_stat.st_atime)
            self.assertAlmostEqual(new_stat.st_mtime, old_stat.st_mtime, delta=1.0)
        finally:
            if os.path.exists(temp_path):
                os.remove(temp_path)

    def test_get_cache_stats_returns_valid_structure(self):
        stats = self.cm.get_cache_stats()
        for key in ("total_files", "total_mb", "total_gb", "max_gb", "max_files", "max_age_hours"):
            self.assertIn(key, stats)
        self.assertIsInstance(stats["total_files"], int)
        self.assertIsInstance(stats["total_mb"], (int, float))

    def test_prune_cache_respects_ttl_and_max_files(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            old_file = os.path.join(tmpdir, "expired0001.m4a")
            keep_1 = os.path.join(tmpdir, "keep0000001.m4a")
            keep_2 = os.path.join(tmpdir, "keep0000002.m4a")
            for p in (old_file, keep_1, keep_2):
                with open(p, "wb") as f:
                    f.write(b"x" * 2048)

            expired_ts = time.time() - (72 * 3600)
            os.utime(old_file, (expired_ts, expired_ts))

            with (
                patch.object(self.cm, "CACHE_DIR", tmpdir),
                patch.object(self.cm, "MAX_CACHE_AGE_HOURS", 48),
                patch.object(self.cm, "MAX_CACHE_FILES", 5),
                patch.object(self.cm, "MAX_CACHE_GB", 1.0),
            ):
                result = self.cm.prune_cache(target_ratio=0.75)

            self.assertFalse(os.path.exists(old_file))
            self.assertTrue(os.path.exists(keep_1))
            self.assertTrue(os.path.exists(keep_2))
            self.assertEqual(result["remaining_files"], 2)


if __name__ == "__main__":
    unittest.main()
