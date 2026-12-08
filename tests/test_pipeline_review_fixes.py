"""Regression tests for the 2026-12-08 cross-family review findings."""
import json
import socket
import tempfile
import unittest
import urllib.error
from pathlib import Path

from tests import pipeline_support  # noqa: F401  (sets CMS_HOME before cms imports)
from cms import config, ingest, search


class ReviewFixesTest(unittest.TestCase):
    def test_vectors_from_another_model_are_not_reused(self):
        self.assertTrue(search.model_matches({}, "a/b"))
        self.assertTrue(search.model_matches({"model": "a/b"}, "a/b"))
        self.assertFalse(search.model_matches({"model": "x/y"}, "a/b"))

    def test_only_unbilled_failures_are_retried(self):
        self.assertTrue(search.retryable(urllib.error.HTTPError("u", 429, "", {}, None)))
        self.assertTrue(search.retryable(urllib.error.HTTPError("u", 503, "", {}, None)))
        self.assertFalse(search.retryable(urllib.error.HTTPError("u", 400, "", {}, None)))
        self.assertFalse(search.retryable(urllib.error.URLError(socket.timeout())))
        self.assertFalse(search.retryable(TimeoutError()))

    def test_export_paths_cannot_leave_the_export(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp) / "export"
            base.mkdir()
            (Path(tmp) / "secret.txt").write_text("x")
            (base / "photo.jpg").write_text("x")
            self.assertIsNone(ingest.exported_file({"photo": "../secret.txt"}, base))
            self.assertIsNotNone(ingest.exported_file({"photo": "photo.jpg"}, base))


if __name__ == "__main__":
    unittest.main()
