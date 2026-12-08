"""Group filtering: single groups, combined mode, disabled and hidden groups."""
import unittest
from unittest import mock

try:
    from . import pipeline_support as support  # noqa: F401
except ImportError:
    import pipeline_support as support  # noqa: F401

from cms import config, describe, search, transcribe


class AllowedGroupsTest(unittest.TestCase):
    def test_single_group_restricts(self):
        with mock.patch.object(config, "GROUPS_ENABLED", ["meme", "art"]):
            self.assertEqual(search.allowed_groups("meme"), {"meme"})

    def test_disabled_group_returns_nothing(self):
        with mock.patch.object(config, "GROUPS_ENABLED", ["meme"]):
            self.assertEqual(search.allowed_groups("video"), set())

    def test_combined_and_none_mean_all_enabled(self):
        with mock.patch.object(config, "GROUPS_ENABLED", ["meme", "video"]), \
                mock.patch.object(config, "SEARCH_MODE", "combined"):
            self.assertEqual(search.allowed_groups(config.COMBINED), {"meme", "video"})
            self.assertEqual(search.allowed_groups(None), {"meme", "video"})

    def test_hidden_is_never_allowed(self):
        with mock.patch.object(config, "GROUPS_ENABLED", ["meme", config.HIDDEN]):
            self.assertEqual(search.allowed_groups(None), {"meme"})
            self.assertEqual(search.allowed_groups(config.HIDDEN), set())


class DescribableKindsTest(unittest.TestCase):
    def test_pictures_can_be_meme_or_art(self):
        self.assertEqual(describe.possible_groups("photo"), {"meme", "art"})
        self.assertEqual(describe.possible_groups("video_message"), {config.HIDDEN})

    def test_video_frames_skipped_without_video_group(self):
        with mock.patch.object(config, "GROUPS_ENABLED", ["meme"]):
            self.assertEqual(describe.describable_kinds(), ["photo", "sticker"])

    def test_video_group_enables_video_kinds(self):
        with mock.patch.object(config, "GROUPS_ENABLED", ["video"]):
            self.assertEqual(describe.describable_kinds(), ["video_file", "animation"])

    def test_round_videos_are_never_transcribed(self):
        with mock.patch.object(config, "GROUPS_ENABLED", ["audio", "meme"]):
            self.assertEqual(transcribe.transcribable_kinds(), ["voice_message", "audio_file"])
        with mock.patch.object(config, "GROUPS_ENABLED", ["meme"]):
            self.assertEqual(transcribe.transcribable_kinds(), [])


if __name__ == "__main__":
    unittest.main()
