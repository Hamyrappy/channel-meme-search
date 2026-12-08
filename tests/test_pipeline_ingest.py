"""Ingest of a synthetic Telegram Desktop export."""
import json
import sqlite3
import unittest

try:
    from . import pipeline_support as support
except ImportError:
    import pipeline_support as support

from cms import config, ingest


MESSAGES = [
    support.message(1, 100, text=["Hello ", {"type": "bold", "text": "world"}]),
    support.message(2, 200, photo="photos/a.jpg", text="album caption"),
    support.message(3, 200, photo="photos/b.jpg"),
    support.message(4, 200, photo="photos/c.jpg"),
    support.message(5, 201, photo="photos/d.jpg"),
    support.message(6, 300, file="video/v.mp4", media_type="video_file", duration_seconds=12),
    support.message(7, 300, file="voice/v.ogg", media_type="voice_message"),
    support.message(8, 400, file="(File exceeds maximum size. Change data exporting settings to download.)"),
    {"id": 9, "type": "service", "date": "2026-01-01T00:01:00", "date_unixtime": "500"},
    support.message(10, 600, photo="photos/e.jpg", forwarded_from="Other"),
    support.message(11, 600, photo="photos/f.jpg"),
]
FILES = ["photos/a.jpg", "photos/b.jpg", "photos/c.jpg", "photos/d.jpg", "video/v.mp4",
         "voice/v.ogg", "photos/e.jpg", "photos/f.jpg"]


class IngestTest(unittest.TestCase):
    def setUp(self):
        support.reset_instance()
        self.export = support.write_export(MESSAGES, FILES)
        self.assertEqual(ingest.run(str(self.export)), 0)
        self.db = sqlite3.connect(config.DB)
        self.db.row_factory = sqlite3.Row
        self.posts = {r["id"]: r for r in self.db.execute("SELECT * FROM posts")}

    def tearDown(self):
        self.db.close()

    def test_kinds_and_service_messages(self):
        kinds = {pid: r["kind"] for pid, r in self.posts.items()}
        self.assertEqual(kinds, {1: "text", 2: "photo", 3: "photo", 4: "photo", 5: "photo",
                                 6: "video_file", 7: "voice_message", 8: "file",
                                 10: "photo", 11: "photo"})

    def test_rich_text_is_flattened(self):
        self.assertEqual(self.posts[1]["text"], "Hello world")

    def test_album_grouping(self):
        grp = {pid: r["grp"] for pid, r in self.posts.items()}
        self.assertEqual([grp[2], grp[3], grp[4]], [2, 2, 2])
        self.assertEqual(grp[5], 5)                 # one second later: a new album
        self.assertEqual(grp[7], 6)                 # media in the same second
        self.assertEqual(grp[11], 11)               # different forward source
        self.assertEqual(grp[1], 1)

    def test_files_are_relative_and_missing_files_are_null(self):
        self.assertEqual(self.posts[2]["file"], "archive/export/photos/a.jpg")
        self.assertIsNone(self.posts[8]["file"])
        self.assertEqual(self.posts[6]["duration"], 12)

    def test_channel_is_bound(self):
        state = json.loads((config.STATE_DIR / "state.json").read_text(encoding="utf-8"))
        self.assertEqual(state["channel_id"], -10012345)
        self.assertEqual(state["max_id"], 11)

    def test_rerun_keeps_descriptions(self):
        self.db.execute("INSERT INTO descr VALUES (2, '{}', 'x/y', 1)")
        self.db.commit()
        self.assertEqual(ingest.run(str(self.export)), 0)
        self.assertEqual(self.db.execute("SELECT count(*) FROM descr").fetchone()[0], 1)
        self.assertEqual(self.db.execute("SELECT count(*) FROM posts").fetchone()[0], 10)


if __name__ == "__main__":
    unittest.main()
