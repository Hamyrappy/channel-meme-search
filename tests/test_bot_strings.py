"""Strings lookup, locales and the strings.json override file."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

try:
    from . import bot_support
except ImportError:
    import bot_support

from cms import config, strings


class StringsTest(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        strings.reload(self.dir / "absent.json")
        self.addCleanup(strings.reload, self.dir / "absent.json")

    def write(self, data) -> Path:
        path = self.dir / "strings.json"
        path.write_text(json.dumps(data, ensure_ascii=False) if not isinstance(data, str) else data,
                        encoding="utf-8")
        strings.reload(path)
        return path

    def test_english_is_default(self):
        with mock.patch.object(config, "LOCALE", "en"):
            self.assertEqual(strings.t("more_button"), "More ▶")
            self.assertEqual(strings.group_label("art"), "🎨 Art")

    def test_russian_labels_match_the_original_bot(self):
        with mock.patch.object(config, "LOCALE", "ru"):
            labels = [strings.group_label(g) for g in ("art", "meme", "video", "audio", "text")]
            self.assertEqual(labels, ["🎨 Арты", "💬 Мемы", "🎬 Видео", "🎙 Аудио", "📝 Тексты"])
            self.assertEqual(strings.t("max_set", n=7), "Верхняя граница теперь № 7.")

    def test_unknown_locale_falls_back_to_english(self):
        with mock.patch.object(config, "LOCALE", "xx"):
            self.assertEqual(strings.t("list_button"), "List")

    def test_missing_key_returns_the_key(self):
        self.assertEqual(strings.t("no.such.key"), "no.such.key")

    def test_every_locale_has_every_english_key(self):
        for locale, table in strings.STRINGS.items():
            self.assertEqual(set(strings.STRINGS["en"]) - set(table), set(), locale)

    def test_formatting_and_bad_template(self):
        self.assertEqual(strings.t("max_set", n=5), "The upper bound is now No. 5.")
        self.write({"max_set": "broken {nope}"})
        with mock.patch.object(config, "LOCALE", "en"):
            self.assertEqual(strings.t("max_set", n=5), "broken {nope}")

    def test_flat_override_applies_to_active_locale(self):
        with mock.patch.object(config, "LOCALE", "ru"):
            self.write({"group.meme": "😂 Смешное"})
            self.assertEqual(strings.group_label("meme"), "😂 Смешное")
            self.assertEqual(strings.group_label("art"), "🎨 Арты")

    def test_per_locale_override(self):
        self.write({"en": {"help": "Custom help for @{bot}"}, "ru": {"help": "Своя справка"}})
        with mock.patch.object(config, "LOCALE", "en"):
            self.assertEqual(strings.t("help", bot="x_bot"), "Custom help for @x_bot")
        with mock.patch.object(config, "LOCALE", "ru"):
            self.assertEqual(strings.t("help", bot="x_bot"), "Своя справка")

    def test_broken_override_file_is_ignored(self):
        with self.assertLogs(level="WARNING"):
            self.write("{not json")
        with mock.patch.object(config, "LOCALE", "en"):
            self.assertEqual(strings.t("list_button"), "List")


if __name__ == "__main__":
    unittest.main()
