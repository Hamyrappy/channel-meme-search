"""Nightly flow: queued posts into the database, pipeline order, queue cleanup."""
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest import mock

try:
    from . import bot_support as support
except ImportError:
    import bot_support as support

from cms import config, nightly

POSTS = """CREATE TABLE posts (id INTEGER PRIMARY KEY, date INTEGER, date_text TEXT, kind TEXT,
           text TEXT, forwarded TEXT, file TEXT, mime TEXT, duration INTEGER, width INTEGER,
           height INTEGER, grp INTEGER)"""


class NightlyTest(unittest.TestCase):
    def setUp(self):
        self.enterContext(support.no_network())
        self.dir = Path(tempfile.mkdtemp())
        self.db = self.dir / "channel.db"
        with sqlite3.connect(self.db) as db:
            db.execute(POSTS)
        self.new = self.dir / "new"
        self.new.mkdir()
        self.enterContext(mock.patch.object(config, "DB", self.db))
        self.enterContext(mock.patch.object(nightly, "NEW", self.new))
        self.enterContext(mock.patch.object(config, "STT_URL", "http://stt"))

    def queue(self, post):
        (self.new / f"{post['message_id']}.json").write_text(json.dumps(post), encoding="utf-8")

    def run_nightly(self, codes=None, fail_download=False):
        commands = []

        def step(command, *args):
            commands.append(command)
            return (codes or {}).get(command, 0)

        def download(file, pid):
            if fail_download:
                raise OSError("network")
            return f"archive/live/{pid}.jpg"
        with mock.patch.object(nightly, "step", step), mock.patch.object(nightly, "download", download):
            code = nightly.main()
        return code, commands

    def test_full_run(self):
        photo = [{"file_id": "p", "width": 10, "height": 20}]
        self.queue({"message_id": 5, "date": 1700000000, "photo": photo, "caption": "hello",
                    "media_group_id": "g"})
        self.queue({"message_id": 6, "date": 1700000000, "photo": photo, "media_group_id": "g"})
        self.queue({"message_id": 7, "date": 1700000001, "text": "just text",
                    "forward_origin": {"chat": {"title": "Elsewhere"}}})
        code, commands = self.run_nightly()
        self.assertEqual(code, 0)
        self.assertEqual(commands, ["describe", "verify", "describe", "verify", "transcribe", "build"])
        rows = sqlite3.connect(self.db).execute("SELECT id, kind, text, forwarded, file, grp FROM posts").fetchall()
        self.assertEqual(rows, [(5, "photo", "hello", None, "archive/live/5.jpg", 5),
                                (6, "photo", "", None, "archive/live/6.jpg", 5),
                                (7, "text", "just text", "Elsewhere", None, 7)])
        self.assertEqual(list(self.new.iterdir()), [])

    def test_failed_download_keeps_the_post_queued(self):
        self.queue({"message_id": 8, "date": 1700000000, "voice": {"file_id": "v", "duration": 3}})
        code, _ = self.run_nightly(fail_download=True)
        self.assertEqual(code, 1)
        self.assertTrue((self.new / "8.json").exists())

    def test_failed_verify_stops_before_build(self):
        self.queue({"message_id": 9, "date": 1700000000, "text": "t"})
        code, commands = self.run_nightly(codes={"verify": 3})
        self.assertEqual((code, commands), (3, ["describe", "verify"]))
        self.assertTrue((self.new / "9.json").exists())

    def test_failed_build_keeps_queue(self):
        self.queue({"message_id": 10, "date": 1700000000, "text": "t"})
        code, _ = self.run_nightly(codes={"build": 2})
        self.assertEqual(code, 2)
        self.assertTrue((self.new / "10.json").exists())

    def test_media_kinds(self):
        self.assertEqual(nightly.media_of({"video_note": {"file_id": "r", "duration": 5}})[0], "video_message")
        self.assertEqual(nightly.media_of({"document": {"file_id": "d", "mime_type": "a/b"}})[:3:2],
                         ("file", "a/b"))
        self.assertEqual(nightly.media_of({"text": "x"})[0], "text")

    def test_big_files_are_not_downloaded(self):
        self.assertIsNone(nightly.download({"file_id": "x", "file_size": nightly.MAX_FILE + 1}, 1))

    def test_step_runs_the_cms_package(self):
        with mock.patch("subprocess.run") as run:
            run.return_value.returncode = 0
            nightly.step("describe", "--workers", "2")
        args, kwargs = run.call_args
        self.assertEqual(args[0][1:], ["-m", "cms", "describe", "--workers", "2"])
        self.assertEqual(kwargs["cwd"], config.ROOT)



class ModelCommandPrefixTest(unittest.TestCase):
    def test_prefix_wraps_model_steps_only(self):
        from cms import nightly
        with mock.patch.object(nightly, "MODEL_COMMAND_PREFIX", ["proxy-run"]):
            self.assertEqual(nightly.step_command("describe")[0], "proxy-run")
            self.assertNotEqual(nightly.step_command("transcribe")[0], "proxy-run")
        with mock.patch.object(nightly, "MODEL_COMMAND_PREFIX", []):
            self.assertEqual(nightly.step_command("build")[1:], ["-m", "cms", "build"])

if __name__ == "__main__":
    unittest.main()
