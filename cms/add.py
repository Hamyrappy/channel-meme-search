"""Folder mode: add memes to the folder by forwarding them to the bot.

A contributor (``CMS_CONTRIBUTORS``, the owner by default) forwards a picture, GIF,
video or audio post to the bot, or sends such a file directly. The bot downloads it
through the Bot API, which serves files up to 20 MB, writes it into ``CMS_ADD_DIR``
inside the folder and puts a reaction on the message. The file name is the date and
the words of the post's caption, so the caption is searchable. The Telegram file_id
is recorded at once, so the bot later sends the meme without uploading it again.

The next ``nightly`` run (or ``python -m cms nightly`` started by hand) indexes the
file like any other added to the folder: describe, verify, transcribe, build. The
same file forwarded twice is saved once: Telegram's ``file_unique_id`` of every
saved file is kept in ``state/media.db``. A photo sent directly, not forwarded,
stays a search by picture.
"""
import datetime
import json
import re
import time
from pathlib import Path

from cms import config, folder, media
from cms.strings import t

MAX_DOWNLOAD = 20 * 1024 * 1024      # the Bot API refuses to serve larger files
MAX_NAME = 60                        # characters of caption kept in a file name
REACTION = "👌"
MEDIA_KEYS = ("photo", "animation", "video", "audio", "voice", "document", "sticker", "video_note")
DIRECT_KEYS = ("animation", "video", "audio", "voice", "document")   # sent directly, not forwarded
VIDEO_SUFFIX = {"video/mp4": ".mp4", "video/webm": ".webm", "video/quicktime": ".mov",
                "video/x-matroska": ".mkv"}
AUDIO_SUFFIX = {"audio/mpeg": ".mp3", "audio/mp3": ".mp3", "audio/mp4": ".m4a", "audio/x-m4a": ".m4a",
                "audio/ogg": ".ogg", "audio/opus": ".opus", "audio/wav": ".wav", "audio/x-wav": ".wav",
                "audio/flac": ".flac", "audio/x-flac": ".flac"}
SCHEMA = "CREATE TABLE IF NOT EXISTS added (unique_id TEXT PRIMARY KEY, path TEXT)"


def log(*parts):
    print(time.strftime("%H:%M:%S"), *parts, flush=True)


# ---------------------------------------------------------------- what a message holds

def forwarded(msg: dict) -> bool:
    return bool(msg.get("forward_origin") or msg.get("forward_date"))


def addable(msg: dict) -> bool:
    """True when the message is meant as a new meme rather than a query.

    Forwarded media of any kind count (unsupported ones get an explanation); of
    directly sent media, everything except a photo, which is a search by picture."""
    keys = MEDIA_KEYS if forwarded(msg) else DIRECT_KEYS
    return any(msg.get(key) for key in keys)


def named_suffix(file: dict):
    """The file's own extension when the folder supports it, else None."""
    suffix = Path(file.get("file_name") or "").suffix.lower()
    return suffix if suffix in folder.KINDS else None


def media_file(msg: dict):
    """(Telegram file object, extension to save it with), or None for unsupported media."""
    if msg.get("photo"):
        return media.largest_photo(msg["photo"]), ".jpg"
    # The MIME type comes first: Telegram turns GIFs into MP4s that often keep a «.gif» name.
    if msg.get("animation"):
        file = msg["animation"]
        mime = file.get("mime_type")
        return file, ".gif" if mime == "image/gif" else VIDEO_SUFFIX.get(mime, ".mp4")
    if msg.get("video"):
        file = msg["video"]
        return file, VIDEO_SUFFIX.get(file.get("mime_type")) or named_suffix(file) or ".mp4"
    if msg.get("audio"):
        file = msg["audio"]
        return file, AUDIO_SUFFIX.get(file.get("mime_type")) or named_suffix(file) or ".mp3"
    if msg.get("voice"):
        return msg["voice"], ".ogg"
    if msg.get("document"):
        file = msg["document"]
        suffix = named_suffix(file)
        return (file, suffix) if suffix else None
    return None   # stickers, round videos, polls


# ---------------------------------------------------------------- naming

def caption_words(msg: dict) -> str:
    """Words of the caption without links, mentions and hashtags, joined by «_»."""
    text = msg.get("caption") or msg.get("text") or ""
    text = re.sub(r"(https?://|t\.me/|www\.)\S+|[@#]\w+", " ", text)
    words = re.findall(r"\w+", text)
    name = ""
    for word in words:
        candidate = f"{name}_{word}" if name else word
        if len(candidate) > MAX_NAME:
            break
        name = candidate
    return name


def file_name(msg: dict, suffix: str) -> str:
    """«2026-12-09_caption_words.jpg», or the date and time when there is no caption."""
    moment = datetime.datetime.fromtimestamp(msg.get("date") or time.time())
    words = caption_words(msg)
    stem = moment.strftime("%Y-%m-%d") + "_" + (words or moment.strftime("%H%M%S"))
    return stem + suffix


def free_path(directory: Path, name: str) -> Path:
    """``directory/name``, or ``stem_2.ext``, ``stem_3.ext``… when it is taken."""
    path = directory / name
    stem, suffix = path.stem, path.suffix
    number = 2
    while path.exists():
        path = directory / f"{stem}_{number}{suffix}"
        number += 1
    return path


def add_dir() -> Path:
    """Where added files go: CMS_ADD_DIR inside the folder (the folder itself when empty)."""
    directory = (config.FOLDER / config.ADD_DIR).resolve()
    inside = directory.relative_to(config.FOLDER)          # ValueError for «../elsewhere»
    if any(part.startswith(".") for part in inside.parts):
        raise ValueError("CMS_ADD_DIR must not be hidden: the folder scan skips hidden folders")
    return directory


# ---------------------------------------------------------------- saving

def known_copy(mdb, unique_id: str):
    """Folder-relative path of an earlier saved copy of this file that still exists."""
    row = mdb.execute("SELECT path FROM added WHERE unique_id=?", (unique_id,)).fetchone()
    if row and (config.FOLDER / row[0]).is_file():
        return row[0]
    return None


def fetch(bot, file: dict) -> bytes:
    path = bot.call("getFile", {"file_id": file["file_id"]})["file_path"]
    if not re.fullmatch(r"[A-Za-z0-9_./-]+", path) or ".." in path.split("/"):
        raise ValueError("invalid Telegram file path")
    return bot.download(path, MAX_DOWNLOAD, timeout=120)


def write(target: Path, data: bytes) -> None:
    """Write through a hidden temporary file, so a folder scan never sees half a file."""
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name("." + target.name + ".part")
    tmp.write_bytes(data)
    tmp.replace(target)


def react(bot, chat_id: int, msg: dict, rel: str) -> None:
    try:
        bot.call("setMessageReaction", {
            "chat_id": chat_id, "message_id": msg["message_id"],
            "reaction": json.dumps([{"type": "emoji", "emoji": REACTION}])})
    except bot.ApiError:
        bot.send(chat_id, t("added", path=rel))


def save(bot, chat_id: int, msg: dict, mdb) -> str:
    """Save the meme of ``msg`` into the folder; its folder-relative path, or None."""
    found = media_file(msg)
    if not found:
        bot.send(chat_id, t("add_unsupported"))
        return None
    file, suffix = found
    mdb.execute(SCHEMA)
    unique = file.get("file_unique_id") or file["file_id"]
    copy = known_copy(mdb, unique)
    if copy:
        bot.send(chat_id, t("add_duplicate", path=copy))
        return None
    if (file.get("file_size") or 0) > MAX_DOWNLOAD:
        bot.send(chat_id, t("add_too_large"))
        return None
    try:
        directory = add_dir()
        data = fetch(bot, file)
        target = free_path(directory, file_name(msg, suffix))
        write(target, data)
    except Exception as error:  # noqa: BLE001 - the contributor is told, the bot goes on
        log("adding a file failed:", type(error).__name__, error)
        bot.send(chat_id, t("add_failed", error=getattr(error, "description", "") or type(error).__name__))
        return None
    rel = target.relative_to(config.FOLDER).as_posix()
    with mdb:
        mdb.execute("INSERT OR REPLACE INTO added VALUES (?,?)", (unique, rel))
    try:
        media.remember(mdb, folder.post_id(rel), msg)
    except Exception as error:  # the file_id store must never break adding
        log("media:", repr(error))
    log("added", rel)
    react(bot, chat_id, msg, rel)
    return rel
