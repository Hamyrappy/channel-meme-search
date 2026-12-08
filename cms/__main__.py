"""Command line: ``python -m cms <command>``.

Pipeline for a new channel: ingest EXPORT_DIR -> describe -> verify -> describe
(redo dropped) -> verify -> transcribe -> build; then ``search`` to try it.
For a folder of files (CMS_SOURCE=folder) the first step is ``ingest-folder [DIR]``.
"""
import argparse
import logging
import sys
import time


def parse_ids(value: str) -> list:
    return [int(x) for x in value.split(",") if x.strip()]


def parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="python -m cms", description="Telegram channel search pipeline")
    sub = ap.add_subparsers(dest="command", required=True)
    p = sub.add_parser("ingest", help="load a Telegram Desktop export into the database")
    p.add_argument("export_dir")
    p = sub.add_parser("ingest-folder", help="index a folder of meme files (CMS_SOURCE=folder)")
    p.add_argument("folder", nargs="?", default=None, help="folder inside CMS_HOME; default CMS_FOLDER")
    p = sub.add_parser("describe", help="describe pictures and videos with the vision model")
    p.add_argument("--limit", type=int, default=0, help="describe at most this many posts")
    p.add_argument("--workers", type=int, default=5, help="parallel requests")
    p.add_argument("--sample", action="store_true", help="spread --limit posts over the whole channel")
    p.add_argument("--ids", type=parse_ids, default=None, help="comma-separated post ids")
    p = sub.add_parser("verify", help="check descriptions against their pictures")
    p.add_argument("--dry-run", action="store_true", help="report only, leave the database untouched")
    sub.add_parser("transcribe", help="transcribe voice messages and audio")
    sub.add_parser("build", help="rebuild the search index")
    p = sub.add_parser("search", help="try a query from the console")
    p.add_argument("query", nargs="+")
    p.add_argument("--group", default=None, help="restrict to one group, or 'all' for every enabled group")
    p = sub.add_parser("estimate", help="estimate the describing cost of an export or a folder")
    p.add_argument("export_dir", help="a Telegram Desktop export or a plain folder of files")
    sub.add_parser("nightly", help="fetch new posts (or rescan the folder) and process them")
    p = sub.add_parser("enrich", help="add gist and subjects to older descriptions (text-only, cheap)")
    p.add_argument("--limit", type=int, default=0)
    p.add_argument("--workers", type=int, default=6)
    p = sub.add_parser("show", help="print stored descriptions for a human to review")
    p.add_argument("--limit", type=int, default=15)
    p = sub.add_parser("forget", help="delete stored descriptions so they are made again")
    p.add_argument("--ids", type=parse_ids, default=None, help="comma-separated post ids; default: all")
    p.add_argument("--yes", action="store_true", help="required when deleting every description")
    sub.add_parser("bot", help="run the Telegram bot")
    p = sub.add_parser("fileids", help="collect Telegram file ids for inline mode (once)")
    p.add_argument("rest", nargs=argparse.REMAINDER)
    return ap


def search(query: str, group: str) -> int:
    from cms import search as search_module
    index = search_module.Index()
    started = time.time()
    results = index.search(query, group)
    print(f"{time.time() - started:.2f} s, {len(results)} results")
    for pid, grp in results[:12]:
        print(pid, grp, index.brief(pid)[:140])
    return 0


def show(limit: int) -> int:
    import json
    import sqlite3
    from cms import config
    db = sqlite3.connect(f"file:{config.DB}?mode=ro", uri=True)
    for pid, data in db.execute("SELECT id, data FROM descr ORDER BY id LIMIT ?", (limit,)):
        d = json.loads(data)
        print(f"#{pid} [{d.get('content_role', '?')}] {d.get('ru', '')}")
        if d.get("text"):
            print("   text:", d["text"][:160])
        print("   tags:", ", ".join(d.get("tags", [])[:10]))
    return 0


def forget(ids, yes: bool) -> int:
    import sqlite3
    from cms import config
    if ids is None and not yes:
        print("refusing to delete every description without --yes", file=sys.stderr)
        return 2
    db = sqlite3.connect(config.DB)
    with db:
        if ids is None:
            n = db.execute("DELETE FROM descr").rowcount
        else:
            n = db.execute(f"DELETE FROM descr WHERE id IN ({','.join('?' * len(ids))})", ids).rowcount
    print(f"{n} descriptions deleted")
    return 0


# Commands that change the database or index files take one instance-wide lock, so
# a manual run and the nightly job's steps never interleave.
WRITE_COMMANDS = ("ingest", "ingest-folder", "describe", "verify", "transcribe", "build", "enrich", "forget")
BUSY = 75                      # EX_TEMPFAIL: try again later


def run(args) -> int:
    command = args.command
    if command in WRITE_COMMANDS:
        from cms import config
        from cms.describe import RunLock
        lock = RunLock(config.WORK / "pipeline.lock")
        if not lock.acquire():
            print(f"another pipeline command is running in {config.ROOT}; try later", file=sys.stderr)
            return BUSY
        try:
            return dispatch(args)
        finally:
            lock.release()
    return dispatch(args)


def dispatch(args) -> int:
    command = args.command
    if command == "ingest":
        from cms import ingest
        return ingest.run(args.export_dir)
    if command == "ingest-folder":
        from cms import folder
        return folder.run(args.folder)
    if command == "describe":
        from cms import describe
        return describe.run(limit=args.limit, workers=args.workers, sample=args.sample, ids=args.ids)
    if command == "verify":
        from cms import verify
        return 0 if verify.run(args.dry_run) is not None else 1
    if command == "transcribe":
        from cms import transcribe
        return transcribe.run()
    if command == "build":
        from cms import search as search_module
        return search_module.build()
    if command == "search":
        return search(" ".join(args.query), args.group)
    if command == "estimate":
        from cms import estimate
        return estimate.run(args.export_dir)
    if command == "enrich":
        from cms import enrich
        return enrich.run(limit=args.limit, workers=args.workers)
    if command == "show":
        return show(args.limit)
    if command == "forget":
        return forget(args.ids, args.yes)
    if command == "bot":
        from cms import bot
        return bot.main() or 0
    if command == "fileids":
        from cms import fileids
        return fileids.main(args.rest) or 0
    if command == "nightly":
        from cms import nightly
        return nightly.main() or 0
    raise ValueError(command)


def main(argv=None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s",
                        datefmt="%H:%M:%S", stream=sys.stdout)
    return run(parser().parse_args(argv))


if __name__ == "__main__":
    sys.exit(main())
