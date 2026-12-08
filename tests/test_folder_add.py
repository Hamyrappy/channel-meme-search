"""Folder mode: adding memes by forwarding them to the bot (cms.add)."""
import json
import unittest
import urllib.parse
from unittest import mock

try:
    from . import pipeline_support as support
    from .test_folder import FolderCase
except ImportError:
    import pipeline_support as support
    from test_folder import FolderCase

from cms import add, bot, config, folder, media

DATE = 1_765_238_400          # 2025-12-09 00:00 UTC; names use local time, so only the prefix is checked


class FakeTelegram:
    """Replaces urlopen: answers getFile and file downloads, records every request."""

    def __init__(self, files: dict, refuse_reaction: bool = False):
        self.files = files                   # file_path -> bytes
        self.requests = []
        self.refuse_reaction = refuse_reaction

    def __call__(self, request, timeout=None):
        url = request if isinstance(request, str) else request.full_url
        if "/file/bot" in url:
            return support.FakeResponse(self.files[url.rsplit("/", 1)[1]])
        method = url.rsplit("/", 1)[1]
        form = dict(urllib.parse.parse_qsl(request.data.decode())) if request.data else {}
        self.requests.append((method, form))
        if method == "getFile":
            return support.FakeResponse({"ok": True, "result": {"file_path": form["file_id"] + ".bin"}})
        if method == "setMessageReaction" and self.refuse_reaction:
            return support.FakeResponse({"ok": False, "error_code": 400, "description": "REACTION_INVALID"})
        return support.FakeResponse({"ok": True, "result": True})

    def methods(self):
        return [method for method, _ in self.requests]

    def texts(self):
        return [form.get("text", "") for method, form in self.requests if method == "sendMessage"]


def message(**media_fields):
    msg = {"message_id": 9, "date": DATE, "from": {"id": 1}, "chat": {"id": 1, "type": "private"},
           "forward_origin": {"type": "channel", "chat": {"id": -100, "title": "Memes"}}}
    msg.update(media_fields)
    return msg


PHOTO = [{"file_id": "small", "file_unique_id": "Us", "width": 90, "height": 90, "file_size": 10},
         {"file_id": "big", "file_unique_id": "Ub", "width": 900, "height": 900, "file_size": 99}]


class AddCase(FolderCase):
    def setUp(self):
        super().setUp()
        self.enterContext(mock.patch.object(bot, "OWNER", 1))
        self.enterContext(mock.patch.object(config, "ALLOWED_USERS", frozenset({7})))
        self.enterContext(mock.patch.object(config, "CONTRIBUTORS", frozenset()))
        self.enterContext(mock.patch.object(config, "CONTRIBUTORS_ALL", False))
        self.enterContext(mock.patch.object(config, "ADD_DIR", "added"))
        self.mdb = media.connect()
        self.addCleanup(self.mdb.close)
        self.enterContext(mock.patch.object(bot, "MDB", self.mdb))
        self.telegram = FakeTelegram({"big.bin": b"PICTURE", "gif.bin": b"MP4", "doc.bin": b"GIF89a"})
        self.enterContext(mock.patch("urllib.request.urlopen", self.telegram))

    def added_files(self):
        base = self.folder / "added"
        return sorted(p.name for p in base.iterdir()) if base.exists() else []


class AddTest(AddCase):
    def test_forwarded_photo_is_saved_named_by_caption_and_indexed(self):
        msg = message(photo=PHOTO, caption="Когда пятница https://t.me/x/1 @memes #funny")
        with mock.patch.object(bot, "photo_query") as search:
            bot.handle_message(bot.empty_state(), msg)
        search.assert_not_called()
        names = self.added_files()
        self.assertEqual(len(names), 1)
        self.assertRegex(names[0], r"^\d{4}-\d{2}-\d{2}_Когда_пятница\.jpg$")
        self.assertEqual((self.folder / "added" / names[0]).read_bytes(), b"PICTURE")
        self.assertEqual(self.telegram.methods(), ["getFile", "setMessageReaction"])
        reaction = json.loads(self.telegram.requests[1][1]["reaction"])
        self.assertEqual(reaction, [{"type": "emoji", "emoji": "👌"}])

        # The file_id is known before indexing, so the bot never uploads the file.
        pid = folder.post_id("added/" + names[0])
        self.assertEqual(media.lookup(self.mdb, [pid]), {pid: ("photo", "big")})
        self.assertEqual(folder.run(None), 0)
        self.assertIn(pid, folder.all_ids())
        self.assertIn("Когда пятница", self.rows()[pid][3])

    def test_same_file_twice_is_saved_once(self):
        bot.handle_message(bot.empty_state(), message(photo=PHOTO))
        bot.handle_message(bot.empty_state(), message(photo=PHOTO))
        self.assertEqual(len(self.added_files()), 1)
        self.assertIn("already in the folder: added/", self.telegram.texts()[0])

    def test_a_deleted_copy_can_be_added_again(self):
        bot.handle_message(bot.empty_state(), message(photo=PHOTO))
        for path in (self.folder / "added").iterdir():
            path.unlink()
        bot.handle_message(bot.empty_state(), message(photo=PHOTO))
        self.assertEqual(len(self.added_files()), 1)

    def test_name_clash_gets_a_number(self):
        bot.handle_message(bot.empty_state(), message(photo=PHOTO, caption="cat"))
        other = [dict(size, file_unique_id="U2") for size in PHOTO]
        bot.handle_message(bot.empty_state(), message(photo=other, caption="cat"))
        names = self.added_files()
        self.assertEqual(len(names), 2)
        self.assertTrue(names[1].endswith("_cat_2.jpg") or names[0].endswith("_cat_2.jpg"))

    def test_direct_photo_stays_a_picture_search(self):
        msg = message(photo=PHOTO)
        del msg["forward_origin"]
        with mock.patch.object(bot, "photo_query") as search:
            bot.handle_message(bot.empty_state(), msg)
        search.assert_called_once()
        self.assertEqual(self.added_files(), [])

    def test_direct_gif_and_gif_document_are_saved(self):
        gif = message(animation={"file_id": "gif", "file_unique_id": "Ug", "mime_type": "video/mp4"})
        del gif["forward_origin"]
        bot.handle_message(bot.empty_state(), gif)
        doc = message(document={"file_id": "doc", "file_unique_id": "Ud", "file_name": "dance.GIF"})
        bot.handle_message(bot.empty_state(), doc)
        suffixes = sorted(name.rsplit(".", 1)[1] for name in self.added_files())
        self.assertEqual(suffixes, ["gif", "mp4"])

    def test_gif_converted_by_telegram_is_saved_as_mp4(self):
        bot.handle_message(bot.empty_state(), message(animation={
            "file_id": "gif", "file_unique_id": "Ug2", "file_name": "dance.gif", "mime_type": "video/mp4"}))
        name = self.added_files()[0]
        self.assertTrue(name.endswith(".mp4"))
        self.assertEqual(folder.kind_of(self.folder / "added" / name), "video_file")

    def test_unsupported_and_too_large(self):
        bot.handle_message(bot.empty_state(), message(sticker={"file_id": "s", "file_unique_id": "Uk"}))
        bot.handle_message(bot.empty_state(), message(
            video={"file_id": "v", "file_unique_id": "Uv", "file_size": add.MAX_DOWNLOAD + 1}))
        self.assertEqual(self.added_files(), [])
        self.assertNotIn("getFile", self.telegram.methods())
        texts = self.telegram.texts()
        self.assertIn("pictures, GIFs, videos and audio", texts[0])
        self.assertIn("20 MB", texts[1])

    def test_reaction_refused_falls_back_to_text(self):
        self.telegram.refuse_reaction = True
        bot.handle_message(bot.empty_state(), message(photo=PHOTO, caption="cat"))
        self.assertIn("Saved: added/", self.telegram.texts()[0])

    def test_add_dir_cannot_leave_the_folder_or_be_hidden(self):
        for value in ("../outside", ".hidden"):
            with mock.patch.object(config, "ADD_DIR", value):
                bot.handle_message(bot.empty_state(), message(photo=PHOTO))
        self.assertEqual([p.name for p in config.ROOT.iterdir() if p.name == "outside"], [])
        self.assertFalse((self.folder / ".hidden").exists())
        self.assertNotIn("getFile", self.telegram.methods())
        self.assertEqual(len([t for t in self.telegram.texts() if "Could not save" in t]), 2)


class ContributorsTest(AddCase):
    def forward_from(self, user_id):
        msg = message(photo=PHOTO)
        msg["from"] = {"id": user_id}
        msg["chat"] = {"id": user_id, "type": "private"}
        with mock.patch.object(bot, "photo_query") as search:
            bot.handle_message(bot.empty_state(), msg)
        return search.called

    def test_only_the_owner_by_default(self):
        self.assertTrue(bot.may_add(bot.empty_state(), 1))
        self.assertFalse(bot.may_add(bot.empty_state(), 7))
        self.assertTrue(self.forward_from(7))          # an allowed user's forward is a picture search
        self.assertEqual(self.added_files(), [])

    def test_listed_ids_and_all_users(self):
        with mock.patch.object(config, "CONTRIBUTORS", frozenset({7})):
            self.assertTrue(bot.may_add(bot.empty_state(), 7))
        with mock.patch.object(config, "CONTRIBUTORS_ALL", True):
            self.assertTrue(bot.may_add(bot.empty_state(), 7))
            self.assertFalse(bot.may_add(bot.empty_state(), 8))   # not allowed to use the bot at all

    def test_help_mentions_adding_only_to_contributors(self):
        self.assertIn("forward it to me", bot.help_text(bot.empty_state(), 1))
        self.assertNotIn("forward it to me", bot.help_text(bot.empty_state(), 7))

    def test_channel_mode_never_adds(self):
        with mock.patch.object(config, "SOURCE", "channel"):
            self.assertFalse(bot.may_add(bot.empty_state(), 1))


class ConfigTest(unittest.TestCase):
    def test_contributor_settings(self):
        import subprocess
        import sys
        from pathlib import Path
        repo = Path(__file__).resolve().parent.parent
        code = "from cms import config; print(config.CONTRIBUTORS_ALL, sorted(config.CONTRIBUTORS), config.ADD_DIR)"

        def run(**env):
            base = {"PATH": "/usr/bin:/bin", "PYTHONPATH": str(repo), "CMS_HOME": str(config.ROOT)}
            return subprocess.run([sys.executable, "-c", code], env=dict(base, **env),
                                  capture_output=True, text=True)

        self.assertEqual(run().stdout.split(), ["False", "[]", "added"])
        self.assertEqual(run(CMS_CONTRIBUTORS="users").stdout.split(), ["True", "[]", "added"])
        self.assertEqual(run(CMS_CONTRIBUTORS="5, 6").stdout.split(), ["False", "[5,", "6]", "added"])
        self.assertIn("CMS_CONTRIBUTORS", run(CMS_CONTRIBUTORS="bob").stderr)


if __name__ == "__main__":
    unittest.main()
