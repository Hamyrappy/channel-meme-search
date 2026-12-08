"""Query-vector cache and hedged provider calls."""
import tempfile
import threading
import time
import unittest
from pathlib import Path

from tests import pipeline_support  # noqa: F401  (sets CMS_HOME before cms imports)
import numpy as np

from cms import search


class QueryCacheTest(unittest.TestCase):
    def test_round_trip_and_eviction(self):
        with tempfile.TemporaryDirectory() as tmp:
            cache = search.QueryCache(Path(tmp) / "q.db", size=2)
            cache.put("m", "a", np.array([1, 0], dtype=np.float32))
            time.sleep(0.01)
            cache.put("m", "b", np.array([0, 1], dtype=np.float32))
            time.sleep(0.01)
            cache.put("m", "c", np.array([1, 1], dtype=np.float32))
            self.assertIsNone(cache.get("m", "a"))
            np.testing.assert_array_equal(cache.get("m", "c"), [1, 1])
            self.assertIsNone(cache.get("other", "c"))

    def test_disabled_cache_stores_nothing(self):
        with tempfile.TemporaryDirectory() as tmp:
            cache = search.QueryCache(Path(tmp) / "q.db", size=0)
            cache.put("m", "a", np.array([1.0], dtype=np.float32))
            self.assertIsNone(cache.get("m", "a"))


class HedgedTest(unittest.TestCase):
    def test_second_copy_wins_when_first_is_slow(self):
        calls = []
        lock = threading.Lock()

        def call():
            with lock:
                calls.append(1)
                n = len(calls)
            time.sleep(1.0 if n == 1 else 0.01)
            return n

        start = time.time()
        self.assertEqual(search.hedged(call, hedge_after=0.05), 2)
        self.assertLess(time.time() - start, 0.5)

    def test_fast_answer_sends_one_request(self):
        calls = []
        self.assertEqual(search.hedged(lambda: calls.append(1) or "ok", hedge_after=0.5), "ok")
        self.assertEqual(len(calls), 1)

    def test_both_failing_raises(self):
        def call():
            time.sleep(0.05)
            raise ValueError("down")
        with self.assertRaises(ValueError):
            search.hedged(call, hedge_after=0.01)


if __name__ == "__main__":
    unittest.main()
