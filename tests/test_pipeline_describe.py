"""Describer: prompt language, response validation, post selection and storage."""
import json
import sqlite3
import unittest
from unittest import mock

try:
    from . import pipeline_support as support
except ImportError:
    import pipeline_support as support

from cms import config, describe
from cms.ingest import connect

GOOD = {"ru": "Кот в скафандре", "text": "", "type": "meme", "content_role": "meme",
        "style": "цифровой рисунок", "mood": "весёлое", "colors": ["серый"], "tags": ["кот"]}


def completion(content, finish_reason="stop"):
    if not isinstance(content, str):
        content = json.dumps(content, ensure_ascii=False)
    return {"choices": [{"finish_reason": finish_reason, "message": {"content": content}}],
            "usage": {"cost": 0.007}}


class PromptTest(unittest.TestCase):
    def test_language_and_channel_come_from_settings(self):
        prompt = describe.system_prompt(about="a channel of cats", language="German")
        self.assertIn("indexing a channel of cats", prompt)
        self.assertIn("search query in German", prompt)
        self.assertIn("German first plus a few English", prompt)
        self.assertNotIn("{", prompt.split("Fields:")[0])

    def test_english_tags(self):
        self.assertIn("search keywords a person might type, in English",
                      describe.system_prompt(language="English"))


class ValidationTest(unittest.TestCase):
    def test_valid_description(self):
        self.assertEqual(describe.validate_description(completion(GOOD)), GOOD)

    def test_rejections(self):
        bad = [
            completion(GOOD, finish_reason="length"),
            completion("not json"),
            completion([1, 2]),
            completion({**GOOD, "ru": "  "}),
            completion({**GOOD, "content_role": "joke"}),
            completion({k: v for k, v in GOOD.items() if k != "mood"}),
            completion({**GOOD, "tags": "кот, пёс"}),
            completion({**GOOD, "colors": ["серый", 3]}),
        ]
        for response in bad:
            with self.subTest(response=response["choices"][0]):
                with self.assertRaises(ValueError):
                    describe.validate_description(response)


class SelectionAndStorageTest(unittest.TestCase):
    def setUp(self):
        support.reset_instance()
        db = connect()
        with db:
            rows = [(1, "photo", "a.jpg"), (2, "video_file", "v.mp4"), (3, "video_message", "r.mp4"),
                    (4, "photo", None), (5, "photo", "b.jpg"), (6, "text", None)]
            for pid, kind, rel in rows:
                db.execute("INSERT INTO posts (id, kind, file, grp) VALUES (?,?,?,?)", (pid, kind, rel, pid))
            db.execute("INSERT INTO descr VALUES (5, '{}', 'x/y', 1)")
        db.close()

    def pending(self, groups, **kwargs):
        with mock.patch.object(config, "GROUPS_ENABLED", groups):
            db = connect()
            ids = [r[0] for r in describe.pending_posts(db, **kwargs)]
            db.close()
            return ids

    def test_only_enabled_groups_and_undescribed_posts(self):
        self.assertEqual(self.pending(["meme"]), [1])
        self.assertEqual(self.pending(["meme", "video"]), [1, 2])
        self.assertEqual(self.pending(["text"]), [])

    def test_ids_and_limit(self):
        self.assertEqual(self.pending(["meme", "video"], ids=[2]), [2])
        self.assertEqual(self.pending(["meme", "video"], limit=1), [1])

    def test_worker_stores_description_with_model(self):
        with mock.patch("urllib.request.urlopen",
                        return_value=support.FakeResponse(completion(GOOD))) as urlopen, \
                mock.patch.object(describe, "image_part", return_value={"type": "image_url"}):
            self.assertEqual(describe.worker((1, ["a.jpg"], "caption: \"hi\"")), (1, 0.007))
        request = urlopen.call_args[0][0]
        self.assertTrue(request.full_url.endswith("/chat/completions"))
        payload = json.loads(request.data)
        self.assertEqual(payload["model"], config.DESCRIBE_MODEL)
        db = sqlite3.connect(config.DB)
        data, model = db.execute("SELECT data, model FROM descr WHERE id=1").fetchone()
        db.close()
        self.assertEqual(json.loads(data)["id"], 1)
        self.assertEqual(model, config.DESCRIBE_MODEL)

    def test_worker_survives_bad_response(self):
        with mock.patch("urllib.request.urlopen",
                        return_value=support.FakeResponse(completion("oops"))), \
                mock.patch.object(describe, "image_part", return_value={"type": "image_url"}):
            self.assertEqual(describe.worker((1, ["a.jpg"], "")), (0, 0))


if __name__ == "__main__":
    unittest.main()
