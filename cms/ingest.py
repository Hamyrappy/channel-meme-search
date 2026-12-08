"""Load a Telegram Desktop channel export (``result.json``) into the search database.

Re-running is safe: posts are updated in place, descriptions and transcripts are kept.

Albums: the export has no ``media_group_id``, so neighbouring media posts published
in the same second (and forwarded from the same source) are treated as one album,
at most 10 in a row as in Telegram. This is a guess: separate posts published in
the same second are glued too. That is why ``grp`` (the id of the album's first
post) is only used as context for the describer (the album caption); the unit of
search and forwarding is always a single post.
"""
import json
import logging
import sqlite3
from pathlib import Path

from cms import config

log = logging.getLogger(__name__)

ALBUM_MAX = 10

SCHEMA = """
CREATE TABLE IF NOT EXISTS posts (
  id INTEGER PRIMARY KEY,      -- post number in the channel
  ts INTEGER, date TEXT,
  kind TEXT,                   -- photo, text, video_file, animation, video_message,
                               -- voice_message, audio_file, sticker, file
  text TEXT, fwd TEXT,         -- post text; where it was forwarded from
  file TEXT, mime TEXT,        -- file path relative to CMS_HOME; NULL if not exported
  duration INTEGER, w INTEGER, h INTEGER,
  grp INTEGER                  -- id of the album's first post (or the post's own id)
);
CREATE TABLE IF NOT EXISTS descr (
  id INTEGER PRIMARY KEY, data TEXT, model TEXT, ts INTEGER
);
CREATE TABLE IF NOT EXISTS transcript (
  id INTEGER PRIMARY KEY, text TEXT, ts INTEGER
);
"""


def connect(timeout: float = 30) -> sqlite3.Connection:
    """Open the instance database, creating its directory and base tables if needed."""
    config.DB.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(config.DB, timeout=timeout)
    db.executescript(SCHEMA)
    return db


def plain(text) -> str:
    """Flatten Telegram's rich text (a string or a list of strings and entity dicts)."""
    if isinstance(text, str):
        return text
    return "".join(t if isinstance(t, str) else t.get("text", "") for t in text or [])


def kind_of(message: dict) -> str:
    """Post kind: photo, the export's media_type, file, or text."""
    if "photo" in message:
        return "photo"
    if message.get("media_type"):
        return message["media_type"]
    if "file" in message:
        return "file"
    return "text"


def exported_file(message: dict, base: Path):
    """Absolute path of the post's exported file, or None if it was not exported."""
    value = message.get("photo") or message.get("file")
    if not value or value.startswith("("):  # "(File exceeds maximum size...)"
        return None
    path = (base / value).resolve()
    try:
        path.relative_to(base.resolve())     # export paths must stay inside the export
    except ValueError:
        return None
    return path if path.exists() else None


def media_path(message: dict, base: Path):
    """Exported file path relative to the instance directory, as stored in ``posts.file``."""
    path = exported_file(message, base)
    if path is None:
        return None
    try:
        return str(path.relative_to(config.ROOT))
    except ValueError:
        raise ValueError(f"The export must be inside the instance directory {config.ROOT}: {path}")


def channel_messages(data: dict) -> list:
    """Regular messages of the export (service messages dropped)."""
    return [m for m in data.get("messages", []) if m.get("type") == "message"]


def post_rows(messages: list, base: Path) -> list:
    """Rows for the posts table, with album grouping by publication second."""
    rows = []
    prev = None
    for m in messages:
        kind = kind_of(m)
        ts = int(m["date_unixtime"])
        media = kind != "text"
        fwd = m.get("forwarded_from")
        if (prev and media and prev["media"] and prev["ts"] == ts
                and prev["fwd"] == fwd and prev["size"] < ALBUM_MAX):
            grp, size = prev["grp"], prev["size"] + 1
        else:
            grp, size = m["id"], 1
        prev = {"ts": ts, "media": media, "grp": grp, "size": size, "fwd": fwd}
        rows.append((m["id"], ts, m["date"], kind, plain(m.get("text")), fwd,
                     media_path(m, base), m.get("mime_type"), m.get("duration_seconds"),
                     m.get("width"), m.get("height"), grp))
    return rows


def bind_channel(data: dict, messages: list) -> None:
    """Record which channel the bot serves in ``state/state.json``.

    The channel id comes from the export (the Bot API expects ``-100<id>``), plus the
    last post number. An already bound channel is left alone.
    """
    state_file = config.STATE_DIR / "state.json"
    state = json.loads(state_file.read_text(encoding="utf-8")) if state_file.exists() else {}
    if state.get("channel_id") or not messages:
        return
    state.update({"channel_id": int(f"-100{data['id']}"), "channel_title": data.get("name", ""),
                  "channel_username": "", "max_id": max(m["id"] for m in messages)})
    state.setdefault("known", {})
    state.setdefault("gone", [])
    config.STATE_DIR.mkdir(parents=True, exist_ok=True)
    state_file.write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")
    log.info("Channel bound: %s %s, last post #%s",
             state["channel_title"], state["channel_id"], state["max_id"])


UPSERT = """INSERT INTO posts VALUES (?,?,?,?,?,?,?,?,?,?,?,?)
    ON CONFLICT(id) DO UPDATE SET ts=excluded.ts, date=excluded.date, kind=excluded.kind,
    text=excluded.text, fwd=excluded.fwd, file=excluded.file, mime=excluded.mime,
    duration=excluded.duration, w=excluded.w, h=excluded.h, grp=excluded.grp"""


def run(export_dir: str) -> int:
    """Ingest an export directory; return a process exit code."""
    base = Path(export_dir).resolve()
    data = json.loads((base / "result.json").read_text(encoding="utf-8"))
    messages = channel_messages(data)
    db = connect()
    with db:
        db.executemany(UPSERT, post_rows(messages, base))
    bind_channel(data, messages)
    total, albums, missing = db.execute("""SELECT count(*), count(DISTINCT grp),
        coalesce(sum(kind != 'text' AND file IS NULL), 0) FROM posts""").fetchone()
    log.info("Posts: %d, after album grouping: %d, media without a file: %d", total, albums, missing)
    for kind, count in db.execute("SELECT kind, count(*) FROM posts GROUP BY kind ORDER BY 2 DESC"):
        log.info("  %s: %d", kind, count)
    db.close()
    return 0
