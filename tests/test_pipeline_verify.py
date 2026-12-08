"""Verification verdicts and the disabled visual model."""
import json
import unittest
from unittest import mock

try:
    from . import pipeline_support as support  # noqa: F401
except ImportError:
    import pipeline_support as support  # noqa: F401

import numpy as np

from cms import config, verify


def items(n):
    return [(k + 1, json.dumps({"ru": f"d{k + 1}"}), f"p{k + 1}.jpg") for k in range(n)]


class JudgeTest(unittest.TestCase):
    def test_own_description_ok(self):
        verdicts = verify.judge(items(2), np.array([[0.6, 0.2], [0.1, 0.5]]), individual=False)
        self.assertEqual([v[0] for v in verdicts.values()], ["ok", "ok"])

    def test_swapped_batch_descriptions_move(self):
        verdicts = verify.judge(items(2), np.array([[0.2, 0.6], [0.55, 0.1]]), individual=False)
        self.assertEqual(verdicts[1][0], "moved")
        self.assertEqual(json.loads(verdicts[1][1]), {"ru": "d2", "id": 1})

    def test_individual_requests_check_only_their_pair(self):
        verdicts = verify.judge(items(2), np.array([[0.2, 0.6], [0.55, 0.1]]), individual=True)
        self.assertEqual([v[0] for v in verdicts.values()], ["dropped", "dropped"])

    def test_low_own_similarity_dropped(self):
        verdicts = verify.judge(items(1), np.array([[0.2]]), individual=True)
        self.assertEqual(verdicts[1][0], "dropped")
        self.assertIsNone(verdicts[1][1])


class DisabledTest(unittest.TestCase):
    def test_skipped_without_visual_model(self):
        with mock.patch.object(config, "VISUAL_MODEL", ""), \
                mock.patch("urllib.request.urlopen", side_effect=AssertionError("network")):
            self.assertEqual(verify.run(), {"ok": 0, "moved": 0, "dropped": 0})



class ContentHashTest(unittest.TestCase):
    def test_enrich_fields_do_not_change_the_hash(self):
        import json as _json
        from cms import verify as _verify
        original = _json.dumps({"ru": "кот", "text": "", "id": 5}, ensure_ascii=False)
        enriched = _json.loads(original)
        enriched.update(gist="кот спит", subjects=["кот"])
        self.assertEqual(_verify.content_hash(_json.dumps(enriched, ensure_ascii=False)),
                         _verify.dhash(original))

if __name__ == "__main__":
    unittest.main()
