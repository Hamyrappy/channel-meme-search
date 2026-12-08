"""The file_id store in state/media.db."""
import sqlite3
import tempfile
import unittest
from pathlib import Path

try:
    from . import bot_support  # noqa: F401
except ImportError:
    import bot_support  # noqa: F401

from cms import media


class MediaStoreTest(unittest.TestCase):
    def setUp(self):
        self.path = Path(tempfile.mkdtemp()) / "state" / "media.db"
        self.db = media.connect(self.path)
        self.addCleanup(self.db.close)

    def test_round_trip(self):
        photo = {"photo": [{"file_id": "small", "width": 90, "height": 90},
                           {"file_id": "big", "width": 1280, "height": 960}]}
        self.assertTrue(media.remember(self.db, 10, photo))
        self.assertTrue(media.remember(self.db, 11, {"video": {"file_id": "vid"}}))
        self.assertEqual(media.lookup(self.db, [10, 11, 12]), {10: ("photo", "big"), 11: ("video", "vid")})
        self.assertEqual(media.known_ids(self.db), {10, 11})

    def test_reopened_store_keeps_data_and_schema(self):
        media.remember(self.db, 5, {"animation": {"file_id": "gif"}, "document": {"file_id": "doc"}})
        self.db.close()
        again = media.connect(self.path)
        self.addCleanup(again.close)
        self.assertEqual(media.lookup(again, [5]), {5: ("animation", "gif")})
        columns = [row[1] for row in again.execute("PRAGMA table_info(media)")]
        self.assertEqual(columns, ["id", "type", "file_id"])

    def test_newer_file_id_replaces_older(self):
        media.remember(self.db, 1, {"sticker": {"file_id": "old"}})
        media.remember(self.db, 1, {"sticker": {"file_id": "new"}})
        self.assertEqual(media.lookup(self.db, [1]), {1: ("sticker", "new")})

    def test_text_and_round_videos_are_not_stored(self):
        self.assertIsNone(media.extract({"text": "hello"}))
        self.assertIsNone(media.extract({"video_note": {"file_id": "round"}}))
        self.assertFalse(media.remember(self.db, 2, {"video_note": {"file_id": "round"}}))
        self.assertEqual(media.lookup(self.db, []), {})

    def test_photo_size_prefers_file_size(self):
        sizes = [{"file_id": "a", "width": 2000, "height": 2000, "file_size": 10},
                 {"file_id": "b", "width": 100, "height": 100, "file_size": 99}]
        self.assertEqual(media.extract({"photo": sizes}), ("photo", "b"))


if __name__ == "__main__":
    unittest.main()
