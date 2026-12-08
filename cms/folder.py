"""Folder source: index a folder of meme files instead of a Telegram channel.

``python -m cms ingest-folder [DIR]`` (default ``CMS_FOLDER``) walks the folder
recursively and keeps the ``posts`` table in step with it:

  - every supported file is one post; its id is a positive 62-bit integer taken
    from the sha1 of its path relative to the folder, so it is stable across runs;
  - ``kind`` comes from the extension (pictures, GIFs, videos, audio; other files
    and hidden files are skipped), ``ts`` is the file's mtime and ``text`` is the
    file name with ``_`` and ``-`` turned into spaces, because names often say
    what the meme is;
  - a new file is inserted; a file whose size or mtime changed is updated and its
    description, verification and transcript are dropped so it is described again;
    a file that disappeared is removed with everything stored about it.

Sizes and mtimes live in the ``folder_files`` table next to ``posts``. The folder
must be inside CMS_HOME, because ``posts.file`` holds paths relative to it.
"""
import hashlib
import json
import logging
import mimetypes
import sqlite3
import subprocess
import time
from pathlib import Path

from cms import config

log = logging.getLogger(__name__)

KINDS = {
    ".jpg": "photo", ".jpeg": "photo", ".png": "photo", ".webp": "photo",
    ".gif": "animation",
    ".mp4": "video_file", ".webm": "video_file", ".mov": "video_file", ".mkv": "video_file",
    ".mp3": "audio_file", ".m4a": "audio_file", ".ogg": "audio_file", ".oga": "audio_file",
    ".opus": "audio_file", ".wav": "audio_file", ".flac": "audio_file",
}
MIME = {".webp": "image/webp", ".mkv": "video/x-matroska", ".m4a": "audio/mp4",
        ".oga": "audio/ogg", ".opus": "audio/ogg", ".flac": "audio/flac"}
TIMED = ("video_file", "animation")      # kinds whose duration places the describer's frames
ID_MASK = (1 << 62) - 1

SCHEMA = """CREATE TABLE IF NOT EXISTS folder_files (
  id INTEGER PRIMARY KEY, path TEXT, size INTEGER, mtime_ns INTEGER)"""


# ---------------------------------------------------------------- scanning

def post_id(rel: str) -> int:
    """Stable post id of a file: 62 bits of the sha1 of its folder-relative path."""
    value = int.from_bytes(hashlib.sha1(rel.encode("utf-8")).digest()[:8], "big") & ID_MASK
    return value or 1


def title(path: Path) -> str:
    """Searchable text from a file name: «cat_on-keyboard.jpg» -> «cat on keyboard»."""
    return " ".join(path.stem.replace("_", " ").replace("-", " ").split())


def kind_of(path: Path):
    return KINDS.get(path.suffix.lower())


def scan(directory) -> tuple:
    """([(folder-relative posix path, absolute path, kind)], skipped count) of a folder.

    Hidden files and folders (names starting with ".") are ignored and not counted."""
    base = Path(directory).resolve()
    found, skipped = [], 0
    for path in sorted(base.rglob("*")):
        rel = path.relative_to(base)
        if any(part.startswith(".") for part in rel.parts) or not path.is_file():
            continue
        kind = kind_of(path)
        if kind is None:
            skipped += 1
            continue
        found.append((rel.as_posix(), path, kind))
    return found, skipped


def duration(path: Path):
    """Seconds of a video, via ffprobe; None when it is unknown."""
    try:
        out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration",
                              "-of", "csv=p=0", str(path)], capture_output=True, text=True,
                             timeout=60, stdin=subprocess.DEVNULL)
        return max(1, round(float(out.stdout.strip())))
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


def inside_home(directory: Path) -> Path:
    """The resolved folder; ValueError when it is outside CMS_HOME."""
    base = Path(directory).resolve()
    try:
        base.relative_to(config.ROOT)
    except ValueError:
        raise ValueError(f"The folder must be inside the instance directory {config.ROOT}: {base}")
    return base


def post_row(pid: int, path: Path, kind: str, stat, seconds) -> tuple:
    """A row of the ``posts`` table, in its column order."""
    stamp = time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(stat.st_mtime))
    mime = MIME.get(path.suffix.lower()) or mimetypes.guess_type(path.name)[0]
    return (pid, int(stat.st_mtime), stamp, kind, title(path), None,
            str(path.relative_to(config.ROOT)), mime, seconds, None, None, pid)


# ---------------------------------------------------------------- forgetting

def table_exists(db, name: str) -> bool:
    return db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)).fetchone() is not None


def forget(db, ids: list, drop_post: bool) -> None:
    """Delete what was derived from these files (and the posts themselves if ``drop_post``)."""
    if not ids:
        return
    marks = ",".join("?" * len(ids))
    tables = ["descr", "transcript", "verified"] + (["posts", "folder_files"] if drop_post else [])
    for table in tables:
        if table_exists(db, table):
            db.execute(f"DELETE FROM {table} WHERE id IN ({marks})", ids)
    for pid in ids:
        for frame in (config.WORK / "frames").glob(f"{pid}_*"):
            frame.unlink(missing_ok=True)


def forget_outside_db(ids: list) -> None:
    """Drop stale Telegram file_ids and picture vectors of changed or removed files."""
    if not ids:
        return
    from cms import media
    mdb = media.connect()
    try:
        mdb.execute(f"DELETE FROM media WHERE id IN ({','.join('?' * len(ids))})", ids)
        mdb.commit()
    finally:
        mdb.close()
    drop_image_vectors(set(ids))


def drop_image_vectors(ids: set) -> None:
    from cms import search
    if not (search.IMG_IDS.exists() and search.IMG_VEC.exists()):
        return
    import numpy as np
    known = json.loads(search.IMG_IDS.read_text())
    if not ids & set(known):
        return
    matrix = np.load(search.IMG_VEC)
    keep = [k for k, pid in enumerate(known) if pid not in ids]
    tmp_ids = search.IMG_IDS.with_suffix(".tmp")
    tmp_ids.write_text(json.dumps([known[k] for k in keep]))
    tmp_ids.replace(search.IMG_IDS)
    tmp_vec = search.IMG_VEC.with_suffix(".tmp")
    with open(tmp_vec, "wb") as fh:
        np.save(fh, matrix[keep])
    tmp_vec.replace(search.IMG_VEC)


# ---------------------------------------------------------------- state

def state_file() -> Path:
    return config.STATE_DIR / "state.json"


def read_state() -> dict:
    path = state_file()
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}


def bind_folder(base: Path) -> None:
    """Record in ``state/state.json`` that this instance serves a folder (no channel fields set)."""
    state = read_state()
    folder = str(base.relative_to(config.ROOT))
    if state.get("source") == "folder" and state.get("folder") == folder:
        return
    state.update({"source": "folder", "folder": folder})
    for key, value in (("channel_id", None), ("channel_title", ""), ("channel_username", ""),
                       ("max_id", 0), ("known", {}), ("gone", [])):
        state.setdefault(key, value)
    config.STATE_DIR.mkdir(parents=True, exist_ok=True)
    tmp = state_file().with_suffix(".tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")
    tmp.replace(state_file())


# ---------------------------------------------------------------- ingest

def sync(base: Path) -> dict:
    """Bring ``posts`` in step with the folder; return counts of what happened."""
    from cms.ingest import UPSERT, connect
    found, skipped = scan(base)
    db = connect()
    db.execute(SCHEMA)
    old = {pid: (path, size, mtime) for pid, path, size, mtime in db.execute(
        "SELECT f.id, f.path, f.size, f.mtime_ns FROM folder_files f JOIN posts p USING(id)")}
    if not found and old:
        db.close()
        raise RuntimeError(f"No supported files in {base}, but {len(old)} are indexed. "
                           "Refusing to forget them all; check that the folder is mounted.")
    stats = {"files": len(found), "added": 0, "changed": 0, "removed": 0, "unchanged": 0,
             "skipped": skipped}
    changed, seen = [], set()
    with db:
        for rel, path, kind in found:
            pid = post_id(rel)
            seen.add(pid)
            st = path.stat()
            before = old.get(pid)
            if before and before[1:] == (st.st_size, st.st_mtime_ns):
                stats["unchanged"] += 1
                # The same file under a moved folder keeps its description.
                file = str(path.relative_to(config.ROOT))
                db.execute("UPDATE posts SET file=? WHERE id=? AND file IS NOT ?", (file, pid, file))
                continue
            stats["changed" if before else "added"] += 1
            if before:
                changed.append(pid)
            seconds = duration(path) if kind in TIMED else None
            db.execute(UPSERT, post_row(pid, path, kind, st, seconds))
            db.execute("INSERT OR REPLACE INTO folder_files VALUES (?,?,?,?)",
                       (pid, rel, st.st_size, st.st_mtime_ns))
        removed = [pid for pid in old if pid not in seen]
        stats["removed"] = len(removed)
        forget(db, changed, drop_post=False)
        forget(db, removed, drop_post=True)
    db.close()
    forget_outside_db(changed + removed)
    return stats


def run(directory: str = None) -> int:
    """Index a folder; return a process exit code."""
    if not config.folder_mode():
        log.error("ingest-folder needs CMS_SOURCE=folder in .env (this instance serves a channel)")
        return 2
    if read_state().get("channel_id"):
        log.error("state/state.json is bound to a channel; refusing to index a folder into it")
        return 2
    try:
        base = inside_home(Path(directory) if directory else config.FOLDER)
    except ValueError as error:
        log.error("%s", error)
        return 2
    if not base.is_dir():
        log.error("No such folder: %s", base)
        return 1
    try:
        stats = sync(base)
    except RuntimeError as error:
        log.error("%s", error)
        return 1
    bind_folder(base)
    log.info("Folder %s: %d files; added %d, changed %d, removed %d, unchanged %d, "
             "unsupported files skipped %d", base, stats["files"], stats["added"], stats["changed"],
             stats["removed"], stats["unchanged"], stats["skipped"])
    return 0


# ---------------------------------------------------------------- lookups for the bot

def posts_info(ids: list) -> dict:
    """{post id: (kind, absolute path, folder-relative path)} for indexed folder files."""
    if not ids or not config.DB.exists():
        return {}
    db = sqlite3.connect(f"file:{config.DB}?mode=ro", uri=True)
    try:
        if not table_exists(db, "folder_files"):
            return {}
        marks = ",".join("?" * len(ids))
        rows = db.execute(f"""SELECT p.id, p.kind, p.file, f.path FROM posts p JOIN folder_files f
            USING(id) WHERE p.id IN ({marks})""", list(ids)).fetchall()
    finally:
        db.close()
    return {pid: (kind, config.ROOT / file, rel) for pid, kind, file, rel in rows if file}


def display_path(pid: int) -> str:
    info = posts_info([pid]).get(pid)
    return info[2] if info else str(pid)


def all_ids() -> list:
    """Every indexed folder file's post id."""
    if not config.DB.exists():
        return []
    db = sqlite3.connect(f"file:{config.DB}?mode=ro", uri=True)
    try:
        if not table_exists(db, "folder_files"):
            return []
        return [row[0] for row in db.execute("SELECT id FROM folder_files")]
    finally:
        db.close()
