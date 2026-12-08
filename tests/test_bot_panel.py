"""Group buttons for separate / combined / single-group configs, old buttons, inline groups."""
import json
import unittest
from unittest import mock

try:
    from . import bot_support as support
except ImportError:
    import bot_support as support

from cms import bot, config, inline, search_ui, strings


class PanelTest(unittest.TestCase):
    def setUp(self):
        self.enterContext(support.no_network())
        strings.reload(config.ROOT / "no-such-strings.json")

    def test_separate_mode_has_a_button_per_enabled_group(self):
        with support.groups(["art", "meme", "video", "audio", "text"]):
            self.assertEqual(bot.panel_buttons(), {"🎨": "art", "💬": "meme", "🎬": "video",
                                                   "🎙": "audio", "📝": "text"})
            self.assertEqual(bot.panel_version(), bot.PANEL_VERSION)
            keyboard = json.loads(bot.keyboard_markup())
            self.assertEqual([b["text"] for b in keyboard["keyboard"][0]], ["🎨", "💬", "🎬", "🎙", "📝"])

    def test_only_enabled_groups_get_buttons(self):
        with support.groups(["meme", "video"]):
            self.assertEqual(bot.panel_buttons(), {"💬": "meme", "🎬": "video"})
            self.assertNotEqual(bot.panel_version(), bot.PANEL_VERSION)

    def test_combined_mode_has_no_panel(self):
        with support.groups(["art", "meme", "video"], mode="combined"):
            self.assertEqual(bot.panel_buttons(), {})
            self.assertEqual(json.loads(bot.keyboard_markup()), {"remove_keyboard": True})
            st = support.state(modes={"7": "video"})
            self.assertEqual(bot.mode_of(st, 7), config.COMBINED)

    def test_single_group_has_no_panel(self):
        with support.groups(["meme"]):
            self.assertEqual(bot.panel_buttons(), {})
            self.assertEqual(bot.mode_of(support.state(), 7), "meme")

    def test_default_and_disabled_stored_group(self):
        with support.groups(["art", "meme"], default="meme"):
            st = support.state(modes={"7": "video", "8": "art"})
            self.assertEqual(bot.mode_of(st, 7), "meme")
            self.assertEqual(bot.mode_of(st, 8), "art")
            self.assertEqual(bot.mode_of(st, 9), "meme")

    def test_old_labels_are_recognised_in_every_locale(self):
        with support.groups():
            old = bot.old_buttons()
        for label in ("🎨 Арты", "💬 Мемы", "🎬 Видео", "🎙 Аудио", "📝 Тексты", "🎲 Случайный",
                      "🎨 Art", "💬 Memes"):
            self.assertIn(label, old)
        self.assertNotIn("🎨", old)

    def test_pressing_an_old_button_refreshes_the_panel_instead_of_searching(self):
        st = support.state(panels={"7": bot.PANEL_VERSION})
        sent = []
        msg = {"from": {"id": 7}, "chat": {"id": 7, "type": "private"}, "text": "🎨 Арты"}
        with support.groups(), \
                mock.patch.object(bot, "is_member", return_value=True), \
                mock.patch.object(bot, "save_state"), \
                mock.patch.object(bot, "send", lambda chat, text, keyboard=False: sent.append(text)), \
                mock.patch.object(search_ui, "run") as run:
            bot.handle_message(st, msg)
        run.assert_not_called()
        self.assertEqual(len(sent), 1)
        self.assertIn("new panel", sent[0])

    def test_button_press_selects_group(self):
        st = support.state(panels={"7": bot.PANEL_VERSION})
        msg = {"from": {"id": 7}, "chat": {"id": 7, "type": "private"}, "text": "🎬"}
        with support.groups(), \
                mock.patch.object(bot, "is_member", return_value=True), \
                mock.patch.object(bot, "save_state"), \
                mock.patch.object(bot, "send"), \
                mock.patch.object(search_ui, "run") as run:
            bot.handle_message(st, msg)
            msg["text"] = "cat"
            bot.handle_message(st, msg)
        self.assertEqual(st["modes"]["7"], "video")
        run.assert_called_once()
        self.assertEqual(run.call_args.args[3:], ("cat", "video"))


class InlineGroupTest(unittest.TestCase):
    def test_separate_mode_prefixes(self):
        with support.groups(["art", "meme", "video"]):
            self.assertEqual(inline.parse("🎨 cat"), ("art", "cat"))
            self.assertEqual(inline.parse("art: cat"), ("art", "cat"))
            self.assertEqual(inline.parse("artistic cat"), ("meme", "artistic cat"))
            self.assertEqual(inline.parse("🎙 talk"), ("meme", "🎙 talk"))   # audio is disabled
            self.assertEqual(inline.parse(""), ("meme", ""))

    def test_russian_prefix_words(self):
        with support.groups(["art", "meme"]), mock.patch.object(config, "LOCALE", "ru"):
            self.assertEqual(inline.parse("арт кот"), ("art", "кот"))
            self.assertEqual(inline.parse("мемы кот"), ("meme", "мемы кот"))

    def test_inline_default_without_memes(self):
        with support.groups(["art", "video"], default="video"):
            self.assertEqual(inline.parse("cat"), ("video", "cat"))

    def test_combined_mode_ignores_prefixes(self):
        with support.groups(["art", "meme"], mode="combined"):
            self.assertEqual(inline.parse("🎨 cat"), (config.COMBINED, "🎨 cat"))

    def test_inline_answer_filters_by_visible_group(self):
        db = bot_media_db()
        for pid in (1, 2, 3):
            db.execute("INSERT INTO media VALUES (?,?,?)", (pid, "photo", f"f{pid}"))
        index = support.FakeIndex({1: "art", 2: "meme", 3: "video"})
        fake = support.FakeBot(mdb=db)
        with support.groups(["art", "meme", "video"], mode="combined"), \
                mock.patch.object(search_ui, "IX", index):
            inline._cache.clear()
            inline.answer(fake, support.state(), {"id": "q", "from": {"id": 5}, "query": "cat"})
        results = json.loads(fake.methods("answerInlineQuery")[0]["results"])
        self.assertEqual([r["id"] for r in results], ["1", "2", "3"])
        with support.groups(["art", "meme", "video"]), mock.patch.object(search_ui, "IX", index):
            inline._cache.clear()
            inline.answer(fake, support.state(), {"id": "q", "from": {"id": 5}, "query": "🎨 cat"})
        results = json.loads(fake.methods("answerInlineQuery")[1]["results"])
        self.assertEqual([(r["id"], r["type"], r["photo_file_id"]) for r in results], [("1", "photo", "f1")])


def bot_media_db():
    import tempfile
    from pathlib import Path
    from cms import media
    return media.connect(Path(tempfile.mkdtemp()) / "media.db")


if __name__ == "__main__":
    unittest.main()
