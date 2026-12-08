"""Subscriber-only access, owner commands and the new-post queue."""
import json
import random
import unittest
from unittest import mock

try:
    from . import bot_support as support
except ImportError:
    import bot_support as support

from cms import bot, inline, search_ui


class FakeApi:
    """Replaces cms.bot.call: records calls and answers getChatMember."""

    def __init__(self, status="left"):
        self.status = status
        self.calls = []

    def __call__(self, method, params=None, **kwargs):
        self.calls.append((method, params or {}))
        if method == "getChatMember":
            return {"status": self.status}
        return {"message_id": 1}

    def texts(self, method="sendMessage"):
        return [p.get("text") for m, p in self.calls if m == method]


class AccessTest(unittest.TestCase):
    def setUp(self):
        self.enterContext(support.no_network())
        self.enterContext(support.groups())
        self.enterContext(mock.patch.object(bot, "OWNER", 1))
        self.enterContext(mock.patch.object(bot, "save_state"))
        bot.MEMBERS.clear()

    def message(self, user, text):
        return {"from": {"id": user}, "chat": {"id": user, "type": "private"}, "text": text}

    def test_non_subscriber_is_refused(self):
        api = FakeApi("left")
        st = support.state(channel_username="somechannel")
        with mock.patch.object(bot, "call", api), mock.patch.object(search_ui, "run") as run:
            bot.handle_message(st, self.message(42, "cat"))
        run.assert_not_called()
        self.assertEqual(api.texts(), ["This bot is for subscribers of the channel @somechannel. "
                                       "Subscribe and write again."])

    def test_membership_answer_is_cached(self):
        api = FakeApi("member")
        with mock.patch.object(bot, "call", api):
            self.assertTrue(bot.is_member(support.state(), 42))
            self.assertTrue(bot.is_member(support.state(), 42))
        self.assertEqual([m for m, _ in api.calls], ["getChatMember"])

    def test_restricted_member_and_api_failure(self):
        with mock.patch.object(bot, "call", lambda *a, **k: {"status": "restricted", "is_member": True}):
            self.assertTrue(bot.is_member(support.state(), 43))

        def broken(*args, **kwargs):
            raise bot.ApiError(400, "user not found")
        with mock.patch.object(bot, "call", broken):
            self.assertFalse(bot.is_member(support.state(), 44))

    def test_owner_needs_no_check_and_unknown_channel_denies(self):
        self.assertTrue(bot.is_member(support.state(channel_id=None), 1))
        self.assertFalse(bot.is_member(support.state(channel_id=None), 45))

    def test_callback_from_non_subscriber(self):
        api = FakeApi("kicked")
        with mock.patch.object(bot, "call", api), mock.patch.object(search_ui, "on_callback") as cb:
            bot.handle_callback(support.state(), {"id": "c1", "from": {"id": 46}, "data": "x:more"})
        cb.assert_not_called()
        self.assertIn("subscribers", api.texts("answerCallbackQuery")[0])

    def test_inline_from_non_subscriber_gets_empty_answer(self):
        fake = support.FakeBot(members=set())
        with mock.patch.object(search_ui, "IX", support.FakeIndex({1: "meme"})):
            inline.answer(fake, support.state(), {"id": "q", "from": {"id": 47}, "query": "cat"})
        answer = fake.methods("answerInlineQuery")[0]
        self.assertEqual(answer["results"], "[]")
        self.assertEqual(json.loads(answer["button"])["text"], "Only for channel subscribers")

    def test_groups_and_other_chats_are_ignored(self):
        api = FakeApi("member")
        msg = {"from": {"id": 42}, "chat": {"id": -5, "type": "group"}, "text": "cat"}
        with mock.patch.object(bot, "call", api):
            bot.handle_message(support.state(), msg)
        self.assertEqual(api.calls, [])

    def test_stats_only_for_owner(self):
        api = FakeApi("member")
        st = support.state(known={"1": "photo", "2": "text"}, gone=[3], panels={"1": bot.PANEL_VERSION,
                                                                                 "42": bot.PANEL_VERSION})
        with mock.patch.object(bot, "call", api):
            bot.handle_message(st, self.message(42, "/stats"))
            self.assertEqual(api.texts(), [])
            bot.handle_message(st, self.message(1, "/stats"))
        self.assertIn("Posts seen: 2 (pictures and videos 1, text 1), deleted numbers: 1", api.texts()[0])


class HelpersTest(unittest.TestCase):
    def test_parse_max(self):
        self.assertEqual(bot.parse_max("https://t.me/c/1234567890/4321"), 4321)
        self.assertEqual(bot.parse_max("t.me/somechannel/77"), 77)
        self.assertEqual(bot.parse_max(" 500 "), 500)
        self.assertIsNone(bot.parse_max("nothing"))

    def test_pick_avoids_gone_and_wrong_kinds(self):
        random.seed(1)
        st = support.state(max_id=100, gone=list(range(1, 90)))
        for _ in range(50):
            self.assertTrue(90 <= bot.pick(st) <= 100)
        st["known"] = {str(i): "photo" for i in range(90, 100)}
        self.assertEqual(bot.pick(st, want={"text"}), 100)

    def test_kind_of(self):
        self.assertEqual(bot.kind_of({"photo": [], "caption": "x"}), "photo")
        self.assertEqual(bot.kind_of({"text": "x"}), "text")
        self.assertEqual(bot.kind_of({}), "other")

    def test_forward_marks_deleted_posts_gone(self):
        def missing(*args, **kwargs):
            raise bot.ApiError(400, "Bad Request: message to forward not found")
        st = support.state(known={"9": "photo"})
        with mock.patch.object(bot, "call", missing):
            self.assertIsNone(bot.forward(st, 7, 9))
        self.assertEqual(st["gone"], [9])
        self.assertNotIn("9", st["known"])

    def test_only_latest_inline_query_per_user_is_answered(self):
        updates = [{"update_id": 1, "inline_query": {"from": {"id": 5}}},
                   {"update_id": 2, "inline_query": {"from": {"id": 5}}},
                   {"update_id": 3, "message": {}}]
        with mock.patch.object(bot, "dispatch") as dispatch:
            self.assertEqual(bot.process(support.state(), updates), 4)
        self.assertEqual([c.args[1]["update_id"] for c in dispatch.call_args_list], [2, 3])


class ChannelPostTest(unittest.TestCase):
    def test_new_post_is_queued_and_its_file_id_stored(self):
        import tempfile
        from pathlib import Path
        from cms import media
        new_dir = Path(tempfile.mkdtemp()) / "new"
        db = media.connect(new_dir.parent / "media.db")
        st = support.state(max_id=10)
        post = {"message_id": 11, "chat": {"id": st["channel_id"], "username": "chan"},
                "date": 0, "photo": [{"file_id": "p", "width": 1, "height": 1}]}
        with mock.patch.object(bot, "NEW_DIR", new_dir), mock.patch.object(bot, "MDB", db), \
                mock.patch.object(bot, "save_state"):
            bot.handle_channel_post(st, post)
            bot.handle_channel_post(st, dict(post, message_id=12, chat={"id": -999}))
        self.assertEqual(json.loads((new_dir / "11.json").read_text())["message_id"], 11)
        self.assertFalse((new_dir / "12.json").exists())
        self.assertEqual((st["max_id"], st["channel_username"], st["known"]), (11, "chan", {"11": "photo"}))
        self.assertEqual(media.lookup(db, [11]), {11: ("photo", "p")})


if __name__ == "__main__":
    unittest.main()
