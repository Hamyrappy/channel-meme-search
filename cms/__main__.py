"""Command line: ``python -m cms <command>``.

Pipeline for a new channel: ingest EXPORT_DIR -> describe -> verify -> describe
(redo dropped) -> verify -> transcribe -> build; then ``search`` to try it.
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
    p = sub.add_parser("estimate", help="estimate the describing cost of an export")
    p.add_argument("export_dir")
    sub.add_parser("nightly", help="fetch new channel posts and process them")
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


def run(args) -> int:
    command = args.command
    if command == "ingest":
        from cms import ingest
        return ingest.run(args.export_dir)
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
