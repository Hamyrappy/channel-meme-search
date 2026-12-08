"""Index build and search on a tiny database: words only, and with fake text vectors."""
import json
import unittest
from unittest import mock

try:
    from . import pipeline_support as support
except ImportError:
    import pipeline_support as support

import numpy as np

from cms import config, search
from cms.ingest import connect

ALL = ["meme", "art", "video", "audio", "text"]

POSTS = [  # id, kind, text, description or None
    (1, "photo", "", {"ru": "Кот в скафандре летит в космосе", "text": "кот в скафандре",
                      "type": "meme", "content_role": "meme", "tags": ["кот", "космос"]}),
    (2, "photo", "", {"ru": "Кот на крыше, акварель", "text": "", "type": "painting",
                      "content_role": "artwork", "tags": ["кот", "крыша"]}),
    (3, "video_file", "кот танцует", None),
    (4, "video_message", "", None),
    (5, "text", "собака без кота", None),
    (6, "photo", "", {"ru": "A dog in a park", "text": "", "type": "photo",
                      "content_role": "artwork", "tags": ["dog"]}),
]


def fake_vector(text: str) -> list:
    """Two-dimensional 'meaning': dogs versus everything else."""
    dog = any(w in text.lower() for w in ("dog", "puppy", "собак"))
    return [1.0, 0.1] if dog else [0.1, 1.0]


def fake_urlopen(calls):
    def urlopen(request, timeout=None):
        payload = json.loads(request.data)
        calls.append(payload)
        data = [{"index": i, "embedding": fake_vector(t)} for i, t in enumerate(payload["input"])]
        return support.FakeResponse({"data": data})
    return urlopen


def fill_database():
    db = connect()
    with db:
        for pid, kind, text, descr in POSTS:
            db.execute("INSERT INTO posts (id, kind, text, grp) VALUES (?,?,?,?)", (pid, kind, text, pid))
            if descr:
                db.execute("INSERT INTO descr VALUES (?,?,?,?)",
                           (pid, json.dumps(descr, ensure_ascii=False), "test/model", 1))
        db.execute("INSERT INTO transcript VALUES (4, 'кот мяукает', 1)")
    db.close()


class LexicalSearchTest(unittest.TestCase):
    """Text vectors and image vectors disabled."""

    def setUp(self):
        support.reset_instance()
        fill_database()
        self.patches = [mock.patch.object(config, "EMBED_MODEL", ""),
                        mock.patch.object(config, "VISUAL_MODEL", ""),
                        mock.patch.object(config, "GROUPS_ENABLED", list(ALL)),
                        mock.patch("urllib.request.urlopen", side_effect=AssertionError("network"))]
        for p in self.patches:
            p.start()
        self.assertEqual(search.build(), 0)
        self.index = search.Index()

    def tearDown(self):
        for p in reversed(self.patches):
            p.stop()

    def test_no_vector_files_without_embed_model(self):
        self.assertFalse(search.VEC.exists())
        self.assertEqual(sorted(self.index.ids), [1, 2, 3, 4, 5, 6])

    def test_word_search_skips_hidden_posts(self):
        found = dict(self.index.search("кот"))
        self.assertEqual(set(found), {1, 2, 3, 5})
        self.assertEqual(found[1], "meme")
        self.assertEqual(found[2], "art")
        self.assertEqual(found[3], "video")
        self.assertEqual(found[5], "text")

    def test_group_restricts(self):
        self.assertEqual(self.index.search("кот", "meme"), [(1, "meme")])
        self.assertEqual(self.index.search("кот", "audio"), [])

    def test_disabled_groups_are_never_returned(self):
        with mock.patch.object(config, "GROUPS_ENABLED", ["meme"]):
            self.assertEqual(self.index.search("кот"), [(1, "meme")])
            self.assertEqual(self.index.search("кот", "art"), [])
            self.assertEqual(self.index.in_group("art"), [])

    def test_combined_mode_returns_all_enabled_groups(self):
        with mock.patch.object(config, "GROUPS_ENABLED", ["meme", "art"]), \
                mock.patch.object(config, "SEARCH_MODE", "combined"):
            found = self.index.search("кот", config.COMBINED)
            self.assertEqual({p for p, _ in found}, {1, 2})
            self.assertEqual(sorted(self.index.in_group(config.COMBINED)), [1, 2, 6])

    def test_meme_lettering_ranks_first(self):
        self.assertEqual(self.index.search("кот в скафандре")[0][0], 1)

    def test_brief_is_first_line_of_document(self):
        self.assertEqual(self.index.brief(1), "Кот в скафандре летит в космосе")
        self.assertEqual(self.index.brief(999), "")

    def test_search_by_image_disabled(self):
        with self.assertRaisesRegex(RuntimeError, "VISUAL_MODEL"):
            self.index.search_image(b"not an image")


class BoostTest(unittest.TestCase):
    def test_lettering_boost_is_bounded(self):
        score = {1: 1.0, 2: 1.0}
        toks = search.stems("кот скафандр")
        lettering = {1: (frozenset(search.stems("кот в скафандре")), " кот в скафандр ")}
        search.boost_lettering(score, toks, lettering)
        self.assertAlmostEqual(score[1], 1.15)
        self.assertEqual(score[2], 1.0)

    def test_rrf(self):
        score = search.rrf([[1, 2], [2]])
        self.assertAlmostEqual(score[2], 1 / 62 + 1 / 61)
        self.assertAlmostEqual(score[1], 1 / 61)


class VectorSearchTest(unittest.TestCase):
    """Fake OpenRouter embeddings: semantic matches without shared words."""

    def setUp(self):
        support.reset_instance()
        fill_database()
        self.calls = []
        self.patches = [mock.patch.object(config, "EMBED_MODEL", "fake/embed"),
                        mock.patch.object(config, "VISUAL_MODEL", ""),
                        mock.patch.object(config, "GROUPS_ENABLED", list(ALL)),
                        mock.patch("urllib.request.urlopen", side_effect=fake_urlopen(self.calls))]
        for p in self.patches:
            p.start()
        self.assertEqual(search.build(), 0)

    def tearDown(self):
        for p in reversed(self.patches):
            p.stop()

    def test_vector_files_written_with_expected_names(self):
        meta = json.loads((config.DB.parent / "vectors.ids.json").read_text())
        matrix = np.load(config.DB.parent / "vectors.npy")
        self.assertEqual(meta["ids"], [1, 2, 3, 4, 5, 6])
        self.assertEqual(matrix.shape, (6, 2))
        self.assertEqual(self.calls[0]["model"], "fake/embed")

    def test_field_vector_sets_hold_only_posts_with_that_field(self):
        index = search.Index()
        for name, (ids, matrix) in index.fields.items():
            self.assertEqual(matrix.shape[0], len(ids))
        if "lettering" in index.fields:
            self.assertLessEqual(len(index.fields["lettering"][0]), 6)

    def test_rebuild_embeds_only_changed_documents(self):
        before = len(self.calls)
        search.build()
        self.assertEqual(len(self.calls), before)

    def test_semantic_match_without_shared_words(self):
        # Full-document ranking only: the 2-d fake space cannot separate field vectors.
        with mock.patch.dict(search.WEIGHTS, {"lettering": 0, "gist": 0}):
            found = [p for p, _ in search.Index().search("puppy")]
        self.assertEqual(set(found[:2]), {5, 6})
        self.assertNotIn(4, found)


if __name__ == "__main__":
    unittest.main()
