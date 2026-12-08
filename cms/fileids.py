"""One pass over the archive to learn the file_id of every post for inline mode (see cms.media).

Each post is forwarded silently to the bot owner, its file_id is taken from the reply
and the forwards are deleted in batches of 50 (deleteMessages): in the private chat
with the bot messages flash and disappear. The pace is about one post per second so
Telegram does not throttle the bot. Already known posts are skipped, so an
interrupted pass resumes where it stopped.

In folder mode (CMS_SOURCE=folder) there is no channel to forward from: each indexed
file is uploaded once, silently, to the owner's private chat, and the file_id of the
upload is recorded; the messages are deleted the same way.

Run from the instance directory: ``python -m cms.fileids [--groups meme,art,video,audio]``.
"""
import argparse
import json
import sqlite3
import time

from cms import bot, config, media

PACE = 1.05                # seconds between forwards
DELETE_BATCH = 50
PROGRESS_EVERY = 200
ATTEMPTS = 5


def log(*parts):
    print(time.strftime("%H:%M:%S"), *parts, flush=True)


def default_groups() -> str:
    return ",".join(g for g in config.GROUPS_ENABLED if g != "text")


def channel_id() -> int:
    state = json.loads((config.STATE_DIR / "state.json").read_text(encoding="utf-8"))
    return state["channel_id"]


def pending_ids(groups: list, known: set) -> list:
    """Indexed posts of ``groups`` without a known file_id, newest first."""
    index = sqlite3.connect(f"file:{config.DB}?mode=ro", uri=True)
    try:
        todo = []
        for group in groups:
            rows = index.execute("SELECT id FROM docs WHERE grp=? ORDER BY id DESC", (group,))
            todo += [row[0] for row in rows if row[0] not in known]
        return todo
    finally:
        index.close()


def delete_forwards(owner: int, trash: list):
    if not trash:
        return
    try:
        bot.call("deleteMessages", {"chat_id": owner, "message_ids": json.dumps(trash)}, attempts=ATTEMPTS)
    except bot.ApiError as error:
        log("could not delete forwards:", error)
    trash.clear()


def forward_one(owner: int, channel: int, pid: int):
    """The forwarded message, or None when the post could not be forwarded."""
    try:
        return bot.call("forwardMessage", {"chat_id": owner, "from_chat_id": channel, "message_id": pid,
                                           "disable_notification": True}, attempts=ATTEMPTS)
    except bot.ApiError as error:
        log(pid, "not forwarded:", error.description)
        return None


def upload_one(owner: int, pid: int, db):
    """Folder mode: the uploaded message (its file_id already recorded), or None."""
    try:
        return bot.send_file(owner, pid, silent=True, mdb=db)
    except bot.TooLarge:
        log(pid, "not uploaded: larger than the 50 MB upload limit")
    except bot.ApiError as error:
        log(pid, "not uploaded:", error.description)
    except OSError as error:
        log(pid, "not uploaded:", type(error).__name__)
    return None


def walk(owner: int, channel, db, todo: list, trash: list, pace: float = PACE) -> tuple:
    """Forward (or, with ``channel`` None, upload) every post of ``todo``;
    return (file_ids learned, posts that failed)."""
    done = failed = 0
    for n, pid in enumerate(todo, 1):
        msg = forward_one(owner, channel, pid) if channel is not None else upload_one(owner, pid, db)
        if msg:
            if channel is not None:
                media.remember(db, pid, msg)
            trash.append(msg["message_id"])
            done += 1
        else:
            failed += 1
        if len(trash) >= DELETE_BATCH:
            delete_forwards(owner, trash)
        if n % PROGRESS_EVERY == 0:
            log(f"{n}/{len(todo)}: learned {done}, failed {failed}")
        time.sleep(pace)
    log(f"done: learned {done}, failed {failed}")
    return done, failed


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    parser.add_argument("--groups", default=default_groups())
    args = parser.parse_args(argv)
    if not config.BOT_TOKEN or not config.OWNER_ID:
        log("CMS_BOT_TOKEN or CMS_OWNER_ID is not set")
        return 78
    db = media.connect()
    todo = pending_ids([g for g in args.groups.split(",") if g], media.known_ids(db))
    log(f"posts to walk: {len(todo)}, about {len(todo) * PACE / 60:.0f} min")
    trash = []
    try:
        walk(config.OWNER_ID, None if config.folder_mode() else channel_id(), db, todo, trash)
    finally:  # whatever happens, no forwards are left in the private chat
        delete_forwards(config.OWNER_ID, trash)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
