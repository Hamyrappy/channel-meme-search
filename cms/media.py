"""Store of Telegram file_ids of channel posts; inline mode cannot work without it.

Telegram builds inline answers only from files the bot already has on its servers
(InlineQueryResultCached*), and the bot learns the file_id of a private channel's
post only when it holds the post itself: when it forwards it or sees it as a new
channel post. Therefore:
  - the bot records the file_id of every post it forwards or sees in the channel;
  - ``cms.fileids`` walks the whole archive once: forwards each post silently to
    the owner, takes the file_id from the reply and deletes the forward at once.
The store is ``state/media.db`` (SQLite in WAL mode): both the bot and fileids write it.
"""
import sqlite3

from cms import config

# Media kinds in the order they are looked for; the names match inline result types.
KINDS = ("animation", "sticker", "video", "voice", "audio", "document")


def db_path():
    return config.STATE_DIR / "media.db"


def connect(path=None) -> sqlite3.Connection:
    path = path or db_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path, timeout=30)
    db.execute("PRAGMA journal_mode=WAL")
    db.execute("CREATE TABLE IF NOT EXISTS media (id INTEGER PRIMARY KEY, type TEXT, file_id TEXT)")
    return db


def largest_photo(sizes: list) -> dict:
    return max(sizes, key=lambda size: size.get("file_size") or size["width"] * size["height"])


def extract(msg: dict):
    """(inline type, file_id) of a Bot API message, or None when it cannot be shown inline."""
    if msg.get("photo"):
        return "photo", largest_photo(msg["photo"])["file_id"]
    for key in KINDS:
        if msg.get(key):
            return key, msg[key]["file_id"]
    return None  # text posts and round videos (video_note) are never shown inline


def remember(db, post_id: int, msg: dict) -> bool:
    """Record the file_id of ``msg`` as post ``post_id``; True when something was stored."""
    found = extract(msg)
    if not found:
        return False
    db.execute("INSERT OR REPLACE INTO media VALUES (?,?,?)", (post_id, found[0], found[1]))
    db.commit()
    return True


def lookup(db, ids: list) -> dict:
    """{post id: (type, file_id)} for those of ``ids`` that are known."""
    if not ids:
        return {}
    query = f"SELECT id, type, file_id FROM media WHERE id IN ({','.join('?' * len(ids))})"
    return {pid: (kind, file_id) for pid, kind, file_id in db.execute(query, list(ids))}


def known_ids(db) -> set:
    return {row[0] for row in db.execute("SELECT id FROM media")}
