"""Pricing math of the cost estimate, with a fake price list."""
import unittest
from unittest import mock

try:
    from . import pipeline_support as support
except ImportError:
    import pipeline_support as support

from cms import config, estimate

PRICES = {
    "vendor/vision": {"prompt": "0.000002", "completion": "0.00001"},
    "vendor/per-image": {"prompt": "0.000003", "completion": "0.000015", "image": "0.0048"},
    "vendor/embed": {"prompt": "0.00000001", "completion": "0"},
    "vendor/visual": {"prompt": "0.0000001", "image": "0.0000001"},
}


def run_estimate(**overrides):
    args = dict(kinds=["photo", "video_file"], describe_model="vendor/vision",
                embed_model="vendor/embed", visual_model="vendor/visual", prompt_chars=3200)
    args.update(overrides)
    every = {"photo": 10, "video_file": 2, "text": 8}
    with_file = {"photo": 9, "video_file": 2}
    return estimate.estimate_cost(every, with_file, PRICES, **args)


class ImagePriceTest(unittest.TestCase):
    def test_token_priced_image_uses_typical_tokens(self):
        usd, tokens, _ = estimate.image_price(PRICES["vendor/vision"])
        self.assertEqual(tokens, estimate.TYPICAL_IMAGE_TOKENS)
        self.assertAlmostEqual(usd, estimate.TYPICAL_IMAGE_TOKENS * 0.000002)

    def test_per_image_price_gives_token_count(self):
        usd, tokens, _ = estimate.image_price(PRICES["vendor/per-image"])
        self.assertAlmostEqual(usd, 0.0048)
        self.assertEqual(tokens, 1600)

    def test_variable_or_missing_prices_are_unknown(self):
        self.assertIsNone(estimate.unit_price({"prompt": "-1"}, "prompt"))
        self.assertIsNone(estimate.unit_price(None, "prompt"))
        self.assertIsNone(estimate.image_price({})[0])


class EstimateCostTest(unittest.TestCase):
    def test_describe_cost(self):
        result = run_estimate()
        self.assertEqual(result["posts"], 11)
        self.assertEqual(result["images"], 9 + 2 * 3)
        prompt_tokens = 3200 // 4 + estimate.CAPTION_TOKENS
        self.assertEqual(result["prompt_tokens"], prompt_tokens)
        expected = (11 * (prompt_tokens * 0.000002 + estimate.OUTPUT_TOKENS * 0.00001)
                    + 15 * estimate.TYPICAL_IMAGE_TOKENS * 0.000002)
        self.assertAlmostEqual(result["describe"]["usd"], expected)

    def test_calibration_order_of_magnitude(self):
        # Observed in production: about $0.007 per picture with a $2/$10 per million model.
        result = run_estimate(kinds=["photo"])
        self.assertTrue(0.005 < result["describe"]["per_post"] < 0.01)

    def test_embedding_and_verify_costs(self):
        result = run_estimate()
        self.assertEqual(result["docs"], 20)
        self.assertAlmostEqual(result["embed_usd"], 20 * estimate.DOC_TOKENS * 0.00000001)
        per_image = estimate.TYPICAL_IMAGE_TOKENS * 0.0000001
        self.assertAlmostEqual(result["verify_usd"],
                               11 * (per_image + estimate.VERIFY_TEXT_TOKENS * 0.0000001))

    def test_unlisted_visual_model_uses_stated_fallback(self):
        result = run_estimate(visual_model="nobody/visual")
        self.assertTrue(result["verify_assumed"])
        self.assertAlmostEqual(result["verify_usd"], 11 * estimate.VERIFY_FALLBACK_USD)
        self.assertIn("assumed", estimate.format_report(result))

    def test_unknown_models(self):
        result = run_estimate(describe_model="nobody/model", visual_model="")
        self.assertIsNone(result["describe"]["usd"])
        self.assertIsNone(result["verify_usd"])
        report = estimate.format_report(result)
        self.assertIn("unknown", report)
        self.assertIn("Verifying: disabled", report)
        self.assertIn("Assumptions", report)


class EstimateRunTest(unittest.TestCase):
    def test_run_counts_export_and_respects_groups(self):
        support.reset_instance()
        messages = [support.message(1, 1, photo="p/1.jpg"),
                    support.message(2, 2, file="v/1.mp4", media_type="video_file"),
                    support.message(3, 3, text="just text")]
        base = support.write_export(messages, ["p/1.jpg", "v/1.mp4"])
        fetched = []

        def urlopen(url, timeout=None):
            fetched.append(url)
            data = [{"id": config.DESCRIBE_MODEL, "pricing": PRICES["vendor/vision"]}]
            return support.FakeResponse({"data": data})

        with mock.patch.object(config, "GROUPS_ENABLED", ["meme"]), \
                mock.patch("urllib.request.urlopen", side_effect=urlopen), \
                mock.patch("builtins.print") as printed:
            self.assertEqual(estimate.run(str(base)), 0)
        report = printed.call_args[0][0]
        self.assertIn("Posts to describe: 1 (photo 1)", report)
        self.assertIn("video_file", report)               # listed as skipped
        self.assertTrue(fetched[0].endswith("/models"))


if __name__ == "__main__":
    unittest.main()
