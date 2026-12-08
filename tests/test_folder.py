"""Folder mode: scanning a folder of files, access modes, uploads, estimate and nightly."""
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
import urllib.parse
from pathlib import Path
from unittest import mock

try:
    from . import pipeline_support as support
    from . import bot_support
except ImportError:
    import pipeline_support as support
    import bot_support

from cms import bot, config, estimate, fileids, folder, media, nightly, search_ui

REPO = Path(__file__).resolve().parent.parent


def write(path: Path, data: bytes = b"\x00", mtime: int = None) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    if mtime is not None:
        os.utime(path, (mtime, mtime))
    return path


class FolderCase(unittest.TestCase):
    """An empty instance switched to folder mode, with the folder at <home>/folder."""

    def setUp(self):
        support.reset_instance()
        self.folder = config.ROOT / "folder"
        self.folder.mkdir()
        self.enterContext(bot_support.no_network())
        self.enterContext(mock.patch.object(config, "SOURCE", "folder"))
        self.enterContext(mock.patch.object(config, "ACCESS", "allowlist"))
        self.enterContext(mock.patch.object(config, "FOLDER", self.folder))
        self.enterContext(mock.patch.object(folder, "duration", lambda path: 7))

    def rows(self) -> dict:
        db = sqlite3.connect(config.DB)
        try:
            return {row[0]: row for row in db.execute("SELECT id, ts, kind, text, file, duration, grp FROM posts")}
        finally:
            db.close()

    def ingest(self) -> int:
        return folder.run(None)


class ScanTest(FolderCase):
    def make_files(self):
        write(self.folder / "cat_on-keyboard.jpg", b"cat", 1_700_000_000)
        write(self.folder / "sub" / "dance.gif", b"gif")
        write(self.folder / "clip.mp4", b"mp4")
        write(self.folder / "song.mp3", b"mp3")
        write(self.folder / "notes.txt", b"text")
        write(self.folder / ".hidden.jpg")
        write(self.folder / ".stfolder" / "x.jpg")

    def test_kinds_ids_and_text(self):
        self.make_files()
        self.assertEqual(self.ingest(), 0)
        rows = self.rows()
        cat = folder.post_id("cat_on-keyboard.jpg")
        self.assertEqual(set(rows), {cat, folder.post_id("sub/dance.gif"), folder.post_id("clip.mp4"),
                                     folder.post_id("song.mp3")})
        self.assertTrue(all(0 < pid < 2 ** 62 for pid in rows))
        self.assertEqual(rows[cat][1:], (1_700_000_000, "photo", "cat on keyboard",
                                         "folder/cat_on-keyboard.jpg", None, cat))
        self.assertEqual(rows[folder.post_id("sub/dance.gif")][2], "animation")
        self.assertEqual(rows[folder.post_id("clip.mp4")][2::3], ("video_file", 7))
        self.assertEqual(rows[folder.post_id("song.mp3")][2], "audio_file")
        state = json.loads((config.STATE_DIR / "state.json").read_text())
        self.assertEqual((state["source"], state["folder"], state["channel_id"]), ("folder", "folder", None))

    def test_ids_are_stable(self):
        self.assertEqual(folder.post_id("a/b.jpg"), folder.post_id("a/b.jpg"))
        self.assertNotEqual(folder.post_id("a/b.jpg"), folder.post_id("a/c.jpg"))
        self.make_files()
        self.ingest()
        first = self.rows()
        self.ingest()
        self.assertEqual(self.rows(), first)

    def test_add_change_remove(self):
        self.make_files()
        self.ingest()
        cat, song, clip = (folder.post_id(n) for n in ("cat_on-keyboard.jpg", "song.mp3", "clip.mp4"))
        db = sqlite3.connect(config.DB)
        with db:
            db.execute("CREATE TABLE IF NOT EXISTS verified (id INTEGER PRIMARY KEY, dhash TEXT, sim REAL)")
            for pid in (cat, song, clip):
                db.execute("INSERT INTO descr VALUES (?, '{}', 'm', 1)", (pid,))
                db.execute("INSERT INTO verified VALUES (?, 'h', 0.5)", (pid,))
            db.execute("INSERT INTO transcript VALUES (?, 'la la', 1)", (song,))
        db.close()
        mdb = media.connect()
        media.remember(mdb, cat, {"photo": [{"file_id": "old", "width": 1, "height": 1}]})
        mdb.close()
        frame = write(config.WORK / "frames" / f"{cat}_0.jpg")
        from cms import search
        import numpy as np
        search.IMG_IDS.parent.mkdir(parents=True, exist_ok=True)
        search.IMG_IDS.write_text(json.dumps([cat, clip]))
        np.save(search.IMG_VEC, np.array([[1.0, 0.0], [0.0, 1.0]], np.float32))

        write(self.folder / "cat_on-keyboard.jpg", b"a new cat", 1_700_000_500)
        (self.folder / "song.mp3").unlink()
        write(self.folder / "new.png")
        self.assertEqual(self.ingest(), 0)

        rows = self.rows()
        self.assertIn(folder.post_id("new.png"), rows)
        self.assertNotIn(song, rows)
        self.assertEqual(rows[cat][1], 1_700_000_500)
        db = sqlite3.connect(config.DB)
        self.assertEqual({r[0] for r in db.execute("SELECT id FROM descr")}, {clip})
        self.assertEqual({r[0] for r in db.execute("SELECT id FROM verified")}, {clip})
        self.assertEqual(db.execute("SELECT count(*) FROM transcript").fetchone()[0], 0)
        db.close()
        mdb = media.connect()
        self.assertEqual(media.lookup(mdb, [cat]), {})
        mdb.close()
        self.assertFalse(frame.exists())
        self.assertEqual(json.loads(search.IMG_IDS.read_text()), [clip])
        self.assertEqual(np.load(search.IMG_VEC).tolist(), [[0.0, 1.0]])

    def test_refuses_in_channel_mode_and_outside_home(self):
        self.make_files()
        with mock.patch.object(config, "SOURCE", "channel"):
            self.assertEqual(self.ingest(), 2)
        self.assertFalse(config.DB.exists())
        self.assertEqual(folder.run(tempfile.mkdtemp()), 2)

    def test_refuses_to_forget_everything_when_the_folder_is_empty(self):
        self.make_files()
        self.ingest()
        for path in list(self.folder.rglob("*")):
            if path.is_file():
                path.unlink()
        self.assertEqual(self.ingest(), 1)
        self.assertEqual(len(self.rows()), 4)

    def test_refuses_a_channel_bound_state(self):
        self.make_files()
        config.STATE_DIR.mkdir(parents=True, exist_ok=True)
        (config.STATE_DIR / "state.json").write_text(json.dumps({"channel_id": -1001}))
        self.assertEqual(self.ingest(), 2)


class ConfigTest(unittest.TestCase):
    def load(self, **env) -> subprocess.CompletedProcess:
        clean = {k: v for k, v in os.environ.items() if not k.startswith("CMS_")}
        clean.update(env, CMS_HOME=tempfile.mkdtemp(), PYTHONPATH=str(REPO))
        code = "from cms import config; print(config.SOURCE, config.ACCESS, sorted(config.ALLOWED_USERS))"
        return subprocess.run([sys.executable, "-c", code], env=clean, capture_output=True, text=True)

    def test_defaults_per_source(self):
        self.assertEqual(self.load().stdout.split(), ["channel", "subscribers", "[]"])
        out = self.load(CMS_SOURCE="folder", CMS_ALLOWED_USERS="5, 7").stdout
        self.assertEqual(out.split(), ["folder", "allowlist", "[5,", "7]"])

    def test_invalid_values_are_refused(self):
        for env in ({"CMS_SOURCE": "disk"}, {"CMS_ACCESS": "everyone"},
                    {"CMS_SOURCE": "folder", "CMS_ACCESS": "subscribers"}, {"CMS_ALLOWED_USERS": "bob"}):
            self.assertNotEqual(self.load(**env).returncode, 0, env)


class AccessTest(FolderCase):
    def setUp(self):
        super().setUp()
        self.enterContext(mock.patch.object(bot, "OWNER", 1))
        self.enterContext(mock.patch.object(config, "ALLOWED_USERS", frozenset({7})))
        self.calls = []
        self.enterContext(mock.patch.object(bot, "call", lambda m, p=None, **k: self.calls.append((m, p))))

    def test_allowlist(self):
        st = bot.empty_state()
        self.assertTrue(bot.is_member(st, 1))
        self.assertTrue(bot.is_member(st, 7))
        self.assertFalse(bot.is_member(st, 8))
        self.assertEqual(self.calls, [])          # no getChatMember

    def test_anyone(self):
        with mock.patch.object(config, "ACCESS", "anyone"):
            self.assertTrue(bot.is_member(bot.empty_state(), 12345))
        self.assertEqual(self.calls, [])

    def test_refusal_names_the_user_id(self):
        msg = {"from": {"id": 8}, "chat": {"id": 8, "type": "private"}, "text": "cat"}
        with mock.patch.object(search_ui, "run") as run:
            bot.handle_message(bot.empty_state(), msg)
        run.assert_not_called()
        self.assertIn("8", self.calls[0][1]["text"])
        self.assertIn("private", self.calls[0][1]["text"])

    def test_channel_posts_are_ignored(self):
        with mock.patch.object(bot, "handle_channel_post") as handle:
            bot.dispatch(bot.empty_state(), {"channel_post": {"chat": {"id": -100}, "message_id": 5}})
        handle.assert_not_called()


class FakeTelegram:
    """Replaces urlopen: records requests and answers like the Bot API."""

    def __init__(self):
        self.requests = []
        self.uploads = 0

    def __call__(self, request, timeout=None):
        method = request.full_url.rsplit("/", 1)[1]
        self.requests.append((method, request))
        multipart = request.get_header("Content-type", "").startswith("multipart/form-data")
        if multipart:
            self.uploads += 1
        file_id = f"F{self.uploads}"
        result = {"message_id": 50 + len(self.requests)}
        if method == "sendPhoto":
            result["photo"] = [{"file_id": file_id, "width": 1, "height": 1}]
        elif method == "sendDocument":
            result["document"] = {"file_id": file_id}
        return support.FakeResponse({"ok": True, "result": result})

    def form(self, k):
        """Parameters of an urlencoded request."""
        return dict(urllib.parse.parse_qsl(self.requests[k][1].data.decode()))


class UploadTest(FolderCase):
    def setUp(self):
        super().setUp()
        write(self.folder / "cat_on-keyboard.jpg", b"JPEGDATA")
        write(self.folder / "big.png", b"x" * 64)
        folder.run(None)
        self.cat = folder.post_id("cat_on-keyboard.jpg")
        self.mdb = media.connect()
        self.addCleanup(self.mdb.close)
        self.enterContext(mock.patch.object(bot, "MDB", self.mdb))
        self.telegram = FakeTelegram()
        self.enterContext(mock.patch("urllib.request.urlopen", self.telegram))

    def test_multipart_body(self):
        body, content_type = bot.multipart({"chat_id": 5, "caption": "1. cat", "skip": None},
                                           {"photo": self.folder / "cat_on-keyboard.jpg"})
        boundary = content_type.split("boundary=")[1]
        self.assertTrue(content_type.startswith("multipart/form-data"))
        self.assertIn(b'name="chat_id"\r\n\r\n5\r\n', body)
        self.assertIn(b'name="photo"; filename="cat_on-keyboard.jpg"\r\nContent-Type: image/jpeg', body)
        self.assertIn(b"JPEGDATA", body)
        self.assertNotIn(b"skip", body)
        self.assertTrue(body.endswith(f"--{boundary}--\r\n".encode()))

    def test_upload_then_reuse(self):
        msg = bot.send_post(bot.empty_state(), 5, self.cat, 3)
        self.assertIsNotNone(msg)
        method, request = self.telegram.requests[0]
        self.assertEqual(method, "sendPhoto")
        self.assertIn(b"3. cat_on-keyboard.jpg", request.data)
        self.assertIn(b"JPEGDATA", request.data)
        self.assertEqual(media.lookup(self.mdb, [self.cat]), {self.cat: ("photo", "F1")})

        bot.send_post(bot.empty_state(), 5, self.cat, 4)
        self.assertEqual(self.telegram.uploads, 1)
        self.assertEqual(self.telegram.requests[1][0], "sendPhoto")
        self.assertEqual(self.telegram.form(1)["photo"], "F1")

    def test_large_picture_goes_as_document_and_huge_is_skipped(self):
        big = folder.post_id("big.png")
        with mock.patch.object(bot, "MAX_PHOTO_UPLOAD", 10):
            bot.send_post(bot.empty_state(), 5, big)
        self.assertEqual(self.telegram.requests[0][0], "sendDocument")
        self.assertEqual(media.lookup(self.mdb, [big])[big][0], "document")

        with mock.patch.object(bot, "MAX_UPLOAD", 4):
            self.assertIsNone(bot.send_post(bot.empty_state(), 5, self.cat))
        method = self.telegram.requests[-1][0]
        self.assertEqual(method, "sendMessage")
        self.assertIn("50 MB", self.telegram.form(-1)["text"])

    def test_fileids_uploads_silently_and_deletes(self):
        trash = []
        done, failed = fileids.walk(1, None, self.mdb, [self.cat], trash, pace=0)
        fileids.delete_forwards(1, trash)
        self.assertEqual((done, failed), (1, 0))
        self.assertIn(b'name="disable_notification"\r\n\r\nTrue', self.telegram.requests[0][1].data)
        self.assertEqual(self.telegram.requests[-1][0], "deleteMessages")
        self.assertEqual(media.lookup(self.mdb, [self.cat]), {self.cat: ("photo", "F1")})


class FolderBot(bot_support.FakeBot):
    """FakeBot with folder-mode delivery; albums answer with one photo per item."""

    MAX_PHOTO_UPLOAD = 10 * 1024 * 1024

    def __init__(self, mdb):
        super().__init__(mdb)
        self.posts = []
        self.files = []

    def call(self, method, params=None, **kwargs):
        if method == "sendMediaGroup":
            self.calls.append((method, params))
            self.files.append(kwargs.get("files"))
            items = json.loads(params["media"])
            return [{"message_id": k, "photo": [{"file_id": f"A{k}", "width": 1, "height": 1}]}
                    for k, _ in enumerate(items)]
        return super().call(method, params, **kwargs)

    def send_post(self, st, chat_id, pid, number=None):
        self.posts.append((pid, number))
        return {"message_id": 1}

    def forward(self, st, chat_id, pid):
        raise AssertionError("folder mode never forwards")


class FolderSearchUiTest(FolderCase):
    def setUp(self):
        super().setUp()
        for k in range(12):
            write(self.folder / f"m{k:02d}.jpg", bytes([k]))
        folder.run(None)
        self.ids = [folder.post_id(f"m{k:02d}.jpg") for k in range(12)]
        self.mdb = media.connect()
        self.addCleanup(self.mdb.close)
        self.enterContext(bot_support.groups(["meme"]))
        index = bot_support.FakeIndex({pid: "meme" for pid in self.ids}, order=self.ids)
        self.enterContext(mock.patch.object(search_ui, "IX", index))
        search_ui.SESSIONS.clear()

    def test_albums_upload_record_and_page(self):
        fake = FolderBot(self.mdb)
        search_ui.start_results(fake, bot_support.state(channel_id=None), 5, "cat", "meme", self.ids)
        album = json.loads(fake.methods("sendMediaGroup")[0]["media"])
        self.assertEqual(len(album), 10)
        self.assertEqual(album[0]["media"], "attach://p0")
        self.assertEqual(album[0]["caption"], "1. m00.jpg")
        self.assertEqual(set(fake.files[0]), {f"p{k}" for k in range(10)})
        self.assertEqual(media.lookup(self.mdb, [self.ids[0]]), {self.ids[0]: ("photo", "A0")})
        self.assertEqual(fake.methods("getChat"), [])       # no channel to ask about protection

        s = search_ui.SESSIONS[5]
        search_ui.dispatch(fake, bot_support.state(channel_id=None), 5, 99, s, [s["sid"], "more"])
        second = json.loads(fake.methods("sendMediaGroup")[1]["media"])
        self.assertEqual([item["caption"] for item in second], ["11. m10.jpg", "12. m11.jpg"])

        search_ui.dispatch(fake, bot_support.state(channel_id=None), 5, 99, s, [s["sid"], "pick", "0"])
        self.assertEqual(fake.posts, [(self.ids[0], 1)])
        search_ui.show_list(fake, 5, 0)
        listing = fake.methods("sendMessage")[-1]["text"]
        self.assertIn("1. m00.jpg: post", listing)

    def test_known_file_ids_are_reused_in_albums(self):
        for k, pid in enumerate(self.ids[:2]):
            media.remember(self.mdb, pid, {"photo": [{"file_id": f"K{k}", "width": 1, "height": 1}]})
        fake = FolderBot(self.mdb)
        search_ui.start_results(fake, bot_support.state(channel_id=None), 5, "cat", "meme", self.ids[:2])
        album = json.loads(fake.methods("sendMediaGroup")[0]["media"])
        self.assertEqual([item["media"] for item in album], ["K0", "K1"])
        self.assertEqual(fake.files[0], {})

    def test_random_works(self):
        fake = FolderBot(self.mdb)
        with bot_support.groups(["video"]):
            index = bot_support.FakeIndex({self.ids[0]: "video"})
            with mock.patch.object(search_ui, "IX", index):
                self.assertTrue(search_ui.random_post(fake, bot_support.state(channel_id=None), 5, "video"))
        self.assertEqual(fake.posts, [(self.ids[0], None)])


class ChannelModeUnchangedTest(unittest.TestCase):
    def test_channel_delivery_forwards_and_albums_send_no_files(self):
        self.assertEqual(config.SOURCE, "channel")
        fake = bot_support.FakeBot()
        st = bot_support.state()
        self.assertTrue(search_ui.deliver(fake, st, 5, 9, 1))
        self.assertEqual(fake.forwarded, [9])
        with mock.patch.object(fake, "call", wraps=fake.call) as call:
            search_ui.send_album(fake, st, 5, [(1, "a"), (2, "b")], 1)
        self.assertEqual(call.call_args.kwargs, {})
        self.assertIn("t.me/c/1234/1", call.call_args.args[1]["media"])

    def test_channel_posts_are_queued(self):
        with mock.patch.object(bot, "handle_channel_post") as handle:
            bot.dispatch(bot_support.state(), {"channel_post": {"chat": {"id": -1001234}, "message_id": 5}})
        handle.assert_called_once()


class EstimateFolderTest(FolderCase):
    def test_counts_a_plain_folder(self):
        write(self.folder / "a.jpg")
        write(self.folder / "b" / "c.png")
        write(self.folder / "d.mp4")
        write(self.folder / "e.txt")
        every, with_file = estimate.count_posts(self.folder)
        self.assertEqual(every, {"photo": 2, "video_file": 1})
        self.assertEqual(with_file, every)

        def urlopen(url, timeout=None):
            data = [{"id": config.DESCRIBE_MODEL, "pricing": {"prompt": "0.000001", "completion": "0.000005"}}]
            return support.FakeResponse({"data": data})
        with bot_support.groups(["meme"]), mock.patch("urllib.request.urlopen", side_effect=urlopen), \
                mock.patch("builtins.print") as printed:
            self.assertEqual(estimate.run(str(self.folder)), 0)
        self.assertIn("Posts to describe: 2 (photo 2)", printed.call_args[0][0])


class NightlyFolderTest(FolderCase):
    def test_rescans_instead_of_the_channel_queue(self):
        commands = []

        def step(command, *args):
            commands.append(command)
            return 0
        with mock.patch.object(nightly, "step", step), mock.patch.object(config, "STT_URL", ""), \
                mock.patch.object(nightly, "ingest_queue", side_effect=AssertionError("channel queue")):
            self.assertEqual(nightly.main(), 0)
        self.assertEqual(commands, ["ingest-folder", "describe", "verify", "describe", "verify", "build"])

    def test_failed_rescan_is_reported(self):
        with mock.patch.object(nightly, "step", lambda c, *a: 1 if c == "ingest-folder" else 0), \
                mock.patch.object(config, "STT_URL", ""):
            self.assertEqual(nightly.main(), 1)


if __name__ == "__main__":
    unittest.main()
