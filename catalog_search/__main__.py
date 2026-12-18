"""Run with python -m catalog_search; no setup beyond Python 3.10+."""

import argparse
import json
import sys

from .catalog import read_rows, synthetic
from .engine import Product
from .server import serve
from .storage import Store, StoreError


def main():
    cli = argparse.ArgumentParser(prog="catalog-search")
    cli.add_argument("--dir", default=".catalog-index", help="Local index directory.")
    commands = cli.add_subparsers(dest="action", required=True)
    build = commands.add_parser("build", help="Publish a full replacement index.")
    source = build.add_mutually_exclusive_group(required=True)
    source.add_argument("--input", help="Read product objects in UTF-8 JSONL.")
    source.add_argument("--synthetic", type=int, metavar="N", help="Build a deterministic demo catalog.")
    update = commands.add_parser("apply", help="Publish an atomic upsert/delete batch.")
    update.add_argument("input")
    query = commands.add_parser("query", help="Rank matches for a query.")
    query.add_argument("q")
    query.add_argument("-k", type=int, default=10)
    query.add_argument("--category", default="", help="Filter to one category.")
    query.add_argument("--explain", action="store_true", help="Show term contributions to each hit.")
    suggest = commands.add_parser("suggest", help="Show terms starting with a prefix.")
    suggest.add_argument("prefix")
    suggest.add_argument("-k", type=int, default=8)
    commands.add_parser("status", help="Check the published generation and integrity.")
    web = commands.add_parser("serve", help="Open a loopback-only read demo.")
    web.add_argument("--port", type=int, default=8026)
    args = cli.parse_args()
    store = Store(args.dir)
    try:
        if args.action == "serve":
            serve(store, args.port)
            return 0
        if args.action == "build":
            products = (
                synthetic(args.synthetic)
                if args.input is None
                else (Product.from_row(row) for row in read_rows(args.input))
            )
            loaded = store.build(products)
        elif args.action == "apply":
            loaded = store.apply(read_rows(args.input))
        else:
            loaded = store.open()
        info = {
            "generation": loaded.ref["id"],
            "recovered": loaded.recovered,
            "documents": len(loaded.index.docs),
        }
        if args.action == "query":
            info.update(
                loaded.index.search(args.q, args.k, category=args.category, explain=args.explain)
            )
        elif args.action == "suggest":
            info.update(suggestions=loaded.index.suggest(args.prefix, args.k))
        else:
            info.update(terms=len(loaded.index.postings), snapshot_bytes=loaded.ref["bytes"])
        print(json.dumps(info, indent=2, ensure_ascii=True))
    except FileNotFoundError as exc:
        print(
            f"Error: file not found ({exc.filename}); check input or build the index first.",
            file=sys.stderr,
        )
        return 2
    except (StoreError, OSError, ValueError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
