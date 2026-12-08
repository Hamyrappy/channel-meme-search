"""Result pages, albums of up to 10 photos, «More» / «List» and group filtering."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

try:
    from . import bot_support as support
except ImportError:
    import bot_support as support

from cms import config, media, search_ui


def media_db(photos=(), others=()):
    db = media.connect(Path(tempfile.mkdtemp()) / "media.db")
    for pid in photos:
        db.execute("INSERT INTO media VALUES (?,?,?)", (pid, "photo", f"file{pid}"))
    for pid in others:
        db.execute("INSERT INTO media VALUES (?,?,?)", (pid, "video", f"file{pid}"))
    db.commit()
    return db


class SearchUiTest(unittest.TestCase):
    CHAT = 7

    def setUp(self):
        self.enterContext(support.no_network())
        self.enterContext(support.groups(["art", "meme", "video"]))
        search_ui.SESSIONS.clear()
        search_ui._protection.update(checked=0.0)

    def use_index(self, posts, order=None):
        index = support.FakeIndex(posts, order)
        self.enterContext(mock.patch.object(search_ui, "IX", index))
        return index

    def footer(self, bot):
        return bot.methods("sendMessage")[-1]

    def press(self, bot, st, action):
        sid = search_ui.SESSIONS[self.CHAT]["sid"]
        search_ui.on_callback(bot, st, {"id": "cb", "data": f"{sid}:{action}",
                                        "message": {"message_id": 99, "chat": {"id": self.CHAT}}})

    def test_photos_come_as_albums_of_ten_then_more(self):
        self.use_index({pid: "art" for pid in range(1, 16)})
        bot = support.FakeBot(mdb=media_db(photos=range(1, 16)))
        st = support.state(channel_username="chan")
        search_ui.run(bot, st, self.CHAT, "cat", "art")
        albums = bot.methods("sendMediaGroup")
        self.assertEqual(len(albums), 1)
        payload = json.loads(albums[0]["media"])
        self.assertEqual(len(payload), 10)
        self.assertEqual(payload[0]["caption"], "1. https://t.me/chan/1")
        footer = self.footer(bot)
        self.assertEqual(footer["text"], "1–10 of 15 · 🎨 Art · «cat»")
        buttons = [b["text"] for b in json.loads(footer["reply_markup"])["inline_keyboard"][0]]
        self.assertEqual(buttons, ["More ▶", "List"])

        self.press(bot, st, "more")
        payload = json.loads(bot.methods("sendMediaGroup")[1]["media"])
        self.assertEqual([p["media"] for p in payload], [f"file{pid}" for pid in range(11, 16)])
        footer = self.footer(bot)
        self.assertEqual(footer["text"], "11–15 of 15 · 🎨 Art · «cat»")
        buttons = [b["text"] for b in json.loads(footer["reply_markup"])["inline_keyboard"][0]]
        self.assertEqual(buttons, ["List"])

        self.press(bot, st, "more")
        self.assertEqual(bot.sent[-1], "Nothing more for this query.")

    def test_uncached_and_gone_posts_are_forwarded_or_skipped(self):
        self.use_index({pid: "art" for pid in range(1, 6)})
        bot = support.FakeBot(mdb=media_db(photos=[1, 2, 4, 5]))
        st = support.state(gone=[4])
        search_ui.run(bot, st, self.CHAT, "cat", "art")
        album = json.loads(bot.methods("sendMediaGroup")[0]["media"])
        self.assertEqual([p["media"] for p in album], ["file1", "file2"])
        self.assertEqual(album[0]["caption"], "1. https://t.me/c/1234/1")
        self.assertEqual(bot.forwarded, [3, 5])   # 3 has no file_id, 5 alone is not an album

    def test_rejected_album_falls_back_to_forwarding(self):
        self.use_index({1: "meme", 2: "meme"})
        bot = support.FakeBot(mdb=media_db(photos=[1, 2]), fail_album=400)
        search_ui.run(bot, support.state(), self.CHAT, "cat", "meme")
        self.assertEqual(bot.forwarded, [1, 2])

    def test_protected_channel_never_uses_cached_files(self):
        self.use_index({1: "art", 2: "art"})
        bot = support.FakeBot(mdb=media_db(photos=[1, 2]), protected=True)
        search_ui.run(bot, support.state(), self.CHAT, "cat", "art")
        self.assertEqual(bot.methods("sendMediaGroup"), [])
        self.assertEqual(bot.forwarded, [1, 2])

    def test_non_picture_group_sends_one_post_per_page(self):
        self.use_index({1: "video", 2: "video", 3: "art"})
        bot = support.FakeBot(mdb=media_db(others=[1, 2]))
        search_ui.run(bot, support.state(), self.CHAT, "dance", "video")
        self.assertEqual(bot.forwarded, [1])
        self.assertEqual(self.footer(bot)["text"], "1–1 of 2 · 🎬 Video · «dance»")

    def test_empty_group_points_to_other_groups(self):
        self.use_index({1: "meme", 2: "meme", 3: "video", 4: "audio"})
        bot = support.FakeBot()
        search_ui.run(bot, support.state(), self.CHAT, "cat", "art")
        self.assertEqual(bot.sent, ["Found nothing in 🎨 Art. Other groups have results: "
                                    "💬 Memes — 2, 🎬 Video — 1. Switch with a button below."])

    def test_combined_mode_searches_every_enabled_group(self):
        self.use_index({1: "meme", 2: "video", 3: "audio", 4: "art"})
        bot = support.FakeBot(mdb=media_db())
        with support.groups(["art", "meme", "video"], mode="combined"):
            search_ui.run(bot, support.state(), self.CHAT, "cat", config.COMBINED)
            self.assertEqual(search_ui.SESSIONS[self.CHAT]["ids"], [1, 2, 4])
            self.assertEqual(bot.forwarded, [1, 2, 4])
            self.assertIn("🔎 Everything", self.footer(bot)["text"])
        self.use_index({3: "audio"})              # only a disabled group matches
        with support.groups(["art", "meme", "video"], mode="combined"):
            search_ui.run(bot, support.state(), self.CHAT, "dog", config.COMBINED)
        self.assertEqual(bot.sent[-1], "Found nothing. Try other words.")

    def test_list_and_pick(self):
        self.use_index({pid: "art" for pid in range(1, 26)})
        bot = support.FakeBot(mdb=media_db())
        st = support.state()
        search_ui.start_results(bot, st, self.CHAT, "cat", "art", list(range(1, 26)))
        self.press(bot, st, "list")
        listing = self.footer(bot)
        self.assertTrue(listing["text"].startswith("🎨 Art · «cat», 1–10 of 25:\n1. post 1"))
        rows = json.loads(listing["reply_markup"])["inline_keyboard"]
        self.assertEqual([len(r) for r in rows], [5, 5, 1])
        self.assertEqual(rows[2][0]["text"], "▶")

        self.press(bot, st, "page:10")
        edited = bot.methods("editMessageText")[-1]
        self.assertEqual(edited["message_id"], 99)
        nav = json.loads(edited["reply_markup"])["inline_keyboard"][2]
        self.assertEqual([b["text"] for b in nav], ["◀", "▶"])

        before = len(bot.forwarded)
        self.press(bot, st, "pick:17")
        self.assertEqual(bot.forwarded[before:], [18])

    def test_expired_or_foreign_callback(self):
        bot = support.FakeBot()
        search_ui.on_callback(bot, support.state(), {"id": "cb", "data": "deadbeef:more",
                                                     "message": {"chat": {"id": self.CHAT}}})
        self.assertEqual(bot.methods("answerCallbackQuery")[0]["text"],
                         "This search has expired. Type the query again.")

    def test_random_collection_of_pictures(self):
        self.use_index({pid: "meme" for pid in range(1, 31)})
        bot = support.FakeBot(mdb=media_db(photos=range(1, 31)))
        self.assertTrue(search_ui.random_post(bot, support.state(), self.CHAT, "meme"))
        s = search_ui.SESSIONS[self.CHAT]
        self.assertEqual(len(s["ids"]), 30)
        self.assertTrue(s["random"])
        self.assertIn("Random batch", self.footer(bot)["text"])

    def test_random_without_index_falls_back(self):
        with mock.patch.object(search_ui, "IX", None):
            self.assertFalse(search_ui.random_post(support.FakeBot(), support.state(), self.CHAT, "meme"))

    def test_no_index(self):
        with mock.patch.object(search_ui, "IX", None):
            bot = support.FakeBot()
            search_ui.run(bot, support.state(), self.CHAT, "cat", "art")
        self.assertEqual(bot.sent, ["Search is not working right now, try again later."])

    def test_load_failure_leaves_search_off(self):
        def broken():
            raise FileNotFoundError("no index")
        with mock.patch.object(search_ui, "IX", "sentinel"):
            self.assertIsNone(search_ui.load(lambda *a: None, factory=broken))
            self.assertIsNone(search_ui.IX)


if __name__ == "__main__":
    unittest.main()
