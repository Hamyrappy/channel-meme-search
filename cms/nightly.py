"""Nightly catch-up: new channel posts -> database -> descriptions -> transcripts -> index.

The bot stores every new channel post in full as ``state/new/<number>.json``. This
job downloads each post's file through the Bot API (which serves files up to 20 MB;
larger posts stay without a file and are found by their caption), inserts the post
into ``posts``, then runs describe and verify twice (the second pass re-describes
posts whose descriptions verification rejected), transcribes speech and rebuilds
the search index. Posts that failed to be described on earlier nights are retried
too, because describe picks up every post without a description.

Queued files are deleted only after the index was rebuilt, so a failed night is
simply retried by the next one. Run it from the instance directory (CMS_HOME) with
any scheduler: ``python -m cms.nightly`` from cron, a systemd timer, or the docker
compose ``nightly`` service, which runs ``cms.schedule``.

In folder mode (CMS_SOURCE=folder) there is no channel queue: the night starts with
``python -m cms ingest-folder`` (new, changed and removed files), then the same
describe, verify, transcribe and build steps.
"""
import json
import os
import sqlite3
import shlex
import subprocess
import sys
import time
from pathlib import Path

from cms import bot, config

NEW = config.STATE_DIR / "new"
LIVE = config.ROOT / "archive" / "live"
MAX_FILE = 20 * 1024 * 1024           # the Bot API refuses to serve larger files
DESCRIBE_WORKERS = config.setting("NIGHTLY_DESCRIBE_WORKERS", "2")
MEDIA_KINDS = (("video_note", "video_message"), ("voice", "voice_message"),
               ("animation", "animation"), ("video", "video_file"), ("audio", "audio_file"),
               ("sticker", "sticker"), ("document", "file"))


def log(*parts):
    print(time.strftime("%H:%M:%S"), *parts, flush=True)


# ---------------------------------------------------------------- one queued post

def media_of(post: dict):
    """(kind in export terms, file object, mime type, duration, width, height)."""
    if post.get("photo"):
        photo = max(post["photo"], key=lambda x: x.get("file_size") or x["width"] * x["height"])
        return "photo", photo, "image/jpeg", None, photo["width"], photo["height"]
    for key, kind in MEDIA_KINDS:
        if post.get(key):
            f = post[key]
            return kind, f, f.get("mime_type"), f.get("duration"), f.get("width"), f.get("height")
    return "text", None, None, None, None, None


def forwarded_from(post: dict):
    origin = post.get("forward_origin") or {}
    return ((origin.get("chat") or {}).get("title")
            or (origin.get("sender_user") or {}).get("first_name")
            or origin.get("sender_user_name") or None)


def download(file: dict, post_id: int):
    """Save a post's file under archive/live/; the path relative to CMS_HOME, or None if too big."""
    if (file.get("file_size") or 0) > MAX_FILE:
        return None
    info = bot.call("getFile", {"file_id": file["file_id"]})
    out = LIVE / f"{post_id}{Path(info['file_path']).suffix or '.bin'}"
    LIVE.mkdir(parents=True, exist_ok=True)
    out.write_bytes(bot.download(info["file_path"], MAX_FILE))
    return str(out.relative_to(config.ROOT))


def post_row(post: dict, kind, mime, duration, width, height, path, album) -> tuple:
    """A row of the ``posts`` table, in its column order."""
    text = post.get("text") or post.get("caption") or ""
    stamp = time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(post["date"]))
    return (post["message_id"], post["date"], stamp, kind, text, forwarded_from(post),
            path, mime, duration, width, height, album)


def queued_files() -> list:
    if not NEW.exists():
        return []
    return sorted(NEW.glob("*.json"), key=lambda p: int(p.stem))


def ingest_queue() -> tuple:
    """Insert queued posts; return ([(file, media group)] done, failed media groups, failures)."""
    db = sqlite3.connect(config.DB, timeout=60)
    albums, failed_albums, done, failures = {}, set(), [], 0
    for queued in queued_files():
        try:
            post = json.loads(queued.read_text(encoding="utf-8"))
        except (OSError, ValueError) as error:
            log("skipping unreadable queue file", queued.name, type(error).__name__)
            failures += 1
            continue
        pid = post["message_id"]
        media_group = post.get("media_group_id")
        album = albums.setdefault(media_group, pid) if media_group else pid
        kind, file, mime, duration, width, height = media_of(post)
        path = None
        if file:
            try:
                path = download(file, pid)
            except Exception as error:
                # Keep the queued post and its file reference for the next night.
                failures += 1
                if media_group:
                    failed_albums.add(media_group)
                log(pid, "download failed:", type(error).__name__)
                continue
        db.execute("INSERT OR REPLACE INTO posts VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                   post_row(post, kind, mime, duration, width, height, path, album))
        done.append((queued, media_group))
    db.commit()
    db.close()
    return done, failed_albums, failures


# ---------------------------------------------------------------- pipeline steps

# Optional command prefix for steps that call model providers (describe, verify,
# build), e.g. a launcher that routes traffic through a proxy or another network
# namespace. Transcription is not prefixed: the speech service is usually local.
MODEL_COMMAND_PREFIX = shlex.split(config.setting("MODEL_COMMAND_PREFIX"))
MODEL_STEPS = ("describe", "verify", "build", "enrich")
FOLDER_STEP = "ingest-folder"


def step_command(command: str, *args: str) -> list:
    """argv for ``python -m cms <command> <args>``, wrapped by the model prefix if set."""
    argv = [sys.executable, "-m", "cms", command, *args]
    if MODEL_COMMAND_PREFIX and command in MODEL_STEPS:
        # Launchers may reset the environment, so pass the instance explicitly.
        code_dir = str(config.CODE.parent)
        argv = [*MODEL_COMMAND_PREFIX, "/usr/bin/env", f"CMS_HOME={config.ROOT}",
                f"PYTHONPATH={code_dir}", *argv]
    return argv


def step(command: str, *args: str) -> int:
    """Run one pipeline step in the instance directory."""
    env = dict(os.environ, CMS_HOME=str(config.ROOT))
    log("running", command, *args)
    return subprocess.run(step_command(command, *args), cwd=config.ROOT, env=env).returncode


def describe_and_verify() -> tuple:
    """Describe -> verify (mismatches are moved, bad ones deleted) -> describe the deleted -> verify.

    Returns (describe exit code of the last pass, verify exit code); a failed verify
    stops at once, because rebuilding on unverified descriptions would publish them."""
    described = 0
    for _ in range(2):
        described = step("describe", "--workers", DESCRIBE_WORKERS)
        verified = step("verify")
        if verified:
            return described, verified
    return described, 0


def transcribe() -> int:
    if not config.STT_URL:
        log("transcription disabled (CMS_STT_URL is empty)")
        return 0
    return step("transcribe")


def main_folder() -> int:
    """Folder mode: rescan the folder, then describe, verify, transcribe and build."""
    scanned = step(FOLDER_STEP)
    if scanned:
        log("folder rescan failed; processing what is already indexed")
    described, verified = describe_and_verify()
    if verified:
        log("verify failed, the index is not rebuilt")
        return verified
    speech = transcribe()
    built = step("build")
    return built or described or speech or scanned


def main() -> int:
    if config.folder_mode():
        return main_folder()
    done, failed_albums, failures = ingest_queue()
    log(f"new posts: {len(done)}, failed downloads: {failures}")
    described, verified = describe_and_verify()
    if verified:
        log("verify failed, the queue is kept for the next run")
        return verified
    speech = transcribe()
    built = step("build")
    if built == 0:
        for queued, media_group in done:
            if media_group not in failed_albums:
                queued.unlink()
    return built or described or speech or int(bool(failures))


if __name__ == "__main__":
    sys.exit(main())
