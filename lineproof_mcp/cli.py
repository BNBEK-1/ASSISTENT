"""Command line for local repositories, and the MCP server."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .indexer import LineproofIndexError, index_repository, load_index, save_index, verify_index
from .mcp_server import LineproofMCPServer
from .search import DEFAULT_THRESHOLD, NO_EVIDENCE, HybridCodeSearch

DEFAULT_INDEX = Path(".lineproof") / "index.json"


def _threshold(value: str) -> float:
    number = float(value)
    if not 0 <= number <= 1:
        raise argparse.ArgumentTypeError("must be from 0 to 1")
    return number


def _positive(value: str) -> int:
    number = int(value)
    if number < 1:
        raise argparse.ArgumentTypeError("must be 1 or more")
    return number


def command_index(args: argparse.Namespace) -> int:
    index = index_repository(args.repo)
    out = save_index(index, args.out or Path(args.repo) / DEFAULT_INDEX)
    print(f"Indexed {len(index.symbols)} code sections at {index.commit_sha[:12]} -> {out}")
    for row in index.skipped:
        print(f"  skipped: {row['path']} ({row['reason']})")
    return 0


def command_search(args: argparse.Namespace) -> int:
    index = load_index(args.index) if args.index else index_repository(args.repo)
    reply = HybridCodeSearch(index).search(args.query, k=args.k, threshold=args.threshold)
    if args.json:
        print(json.dumps(reply, indent=2, ensure_ascii=False))
        return 0
    if reply["abstained"]:
        print(f"{NO_EVIDENCE} (top confidence={reply['top_confidence']:.3f})")
        return 0
    for row in reply["results"]:
        print(f"{row['rank']}. [{row['confidence']:.3f}] {row['line_range']}  {row['kind']} {row['name']}".rstrip())
        print(f"   {row['signature']}")
        if row["permalink"]:
            print(f"   {row['permalink']}")
    return 0


def command_verify(args: argparse.Namespace) -> int:
    report = verify_index(load_index(args.index or Path(args.repo) / DEFAULT_INDEX), repo_root=args.repo)
    if args.json:
        print(json.dumps(report, indent=2, ensure_ascii=False))
    else:
        print(f"{'VERIFIED' if report['ok'] else 'OUT OF DATE'}: {report['verified']}/{report['total_symbols']} verified, "
              f"{report['moved']} moved, {report['drifted']} changed, {report['missing']} missing")
        for issue in report["issues"]:
            print(f"  [{issue['status']}] {issue['line_range']}  {issue['reason']}")
    return 0 if report["ok"] else 1


def command_serve_mcp(args: argparse.Namespace) -> int:
    LineproofMCPServer(args.repo).serve_stdio()
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="lineproof", description="Search a local repository with exact, checked line numbers.")
    commands = parser.add_subparsers(dest="command", required=True)

    index = commands.add_parser("index", help="save an index of a local repository")
    index.add_argument("repo")
    index.add_argument("--out", help=f"where to save it (default: {DEFAULT_INDEX.as_posix()} in the repository)")
    index.set_defaults(run=command_index)

    search = commands.add_parser("search", help="search in English or Hinglish")
    search.add_argument("query")
    search.add_argument("--repo", default=".")
    search.add_argument("--index", help="search a saved index instead of the files as they are now")
    search.add_argument("-k", type=_positive, default=5, help="number of results")
    search.add_argument("--threshold", type=_threshold, default=DEFAULT_THRESHOLD)
    search.add_argument("--json", action="store_true")
    search.set_defaults(run=command_search)

    verify = commands.add_parser("verify", help="compare a saved index with the files on disk")
    verify.add_argument("--repo", default=".")
    verify.add_argument("--index")
    verify.add_argument("--json", action="store_true")
    verify.set_defaults(run=command_verify)

    serve = commands.add_parser("serve-mcp", help="run the MCP server")
    serve.add_argument("--repo", help="repository to index at the start")
    serve.set_defaults(run=command_serve_mcp)
    return parser


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    args = build_parser().parse_args(argv)
    try:
        return args.run(args)
    except (LineproofIndexError, OSError) as problem:
        print(f"Error: {problem}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
