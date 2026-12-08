"""Transcription: disabled without STT_URL, raw-bytes contract with it."""
import json
import sqlite3
import unittest
from unittest import mock

try:
    from . import pipeline_support as support
except ImportError:
    import pipeline_support as support

from cms import config, transcribe
from cms.ingest import connect


class TranscribeTest(unittest.TestCase):
    def setUp(self):
        support.reset_instance()
        (config.ROOT / "voice.ogg").write_bytes(b"OggS-audio")
        db = connect()
        with db:
            db.execute("INSERT INTO posts (id, kind, file, grp) VALUES (1, 'voice_message', 'voice.ogg', 1)")
        db.close()

    def test_disabled_without_url(self):
        with mock.patch.object(config, "STT_URL", ""), \
                mock.patch("urllib.request.urlopen", side_effect=AssertionError("network")), \
                self.assertLogs("cms.transcribe", level="INFO") as logs:
            self.assertEqual(transcribe.run(), 0)
        self.assertIn("disabled", "\n".join(logs.output))

    def test_posts_raw_bytes_and_stores_text(self):
        reply = {"ok": True, "text": " Привет ", "duration": 1.0}
        with mock.patch.object(config, "STT_URL", "http://stt.local/transcribe"), \
                mock.patch.object(config, "GROUPS_ENABLED", ["audio"]), \
                mock.patch("urllib.request.urlopen", return_value=support.FakeResponse(reply)) as urlopen:
            self.assertEqual(transcribe.run(), 0)
        request = urlopen.call_args[0][0]
        self.assertEqual(request.full_url, "http://stt.local/transcribe")
        self.assertEqual(request.data, b"OggS-audio")
        self.assertEqual(request.get_header("Content-type"), "application/octet-stream")
        db = sqlite3.connect(config.DB)
        self.assertEqual(db.execute("SELECT text FROM transcript WHERE id=1").fetchone()[0], "Привет")
        db.close()

    def test_refusal_is_an_error(self):
        reply = {"ok": False, "error": "ValueError: bad audio"}
        with mock.patch.object(config, "STT_URL", "http://stt.local/transcribe"), \
                mock.patch.object(config, "GROUPS_ENABLED", ["audio"]), \
                mock.patch("urllib.request.urlopen", return_value=support.FakeResponse(reply)):
            self.assertEqual(transcribe.run(), 1)


if __name__ == "__main__":
    unittest.main()
