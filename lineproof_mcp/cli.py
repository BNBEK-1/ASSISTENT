"""Command-line interface for Lineproof MCP."""

from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path

from .indexer import index_repository, load_index, save_index, verify_index
from .mcp_server import LineproofMCPServer
from .search import HybridCodeSearch

DEFAULT_INDEX_FILE = ".lineproof/index.json"


def _parse_threshold(value: str) -> float:
    parsed = float(value)
    if not math.isfinite(parsed) or not (0.0 <= parsed <= 1.0):
        raise argparse.ArgumentTypeError("Threshold must be a finite number between 0.0 and 1.0.")
    return parsed


def _parse_positive_int(value: str) -> int:
    parsed = int(value)
    if parsed < 1:
        raise argparse.ArgumentTypeError("Value must be >= 1.")
    return parsed


def _cmd_index(args: argparse.Namespace) -> int:
    index = index_repository(args.repo)
    out_path = Path(args.out) if args.out else (Path(args.repo) / DEFAULT_INDEX_FILE)
    save_index(index, out_path)
    print(f"Indexed {len(index.symbols)} symbols at commit {index.commit_sha[:12]} -> {out_path}")
    return 0


def _cmd_search(args: argparse.Namespace) -> int:
    index = load_index(args.index) if args.index else index_repository(args.repo)
    engine = HybridCodeSearch(index)
    result = engine.search(args.query, k=args.k, threshold=args.threshold)
    if args.json:
        print(json.dumps(result, indent=2))
        return 0
    if result["abstained"]:
        print(f"Not enough evidence in repository. (top confidence={result.get('top_confidence', 0.0):.3f})")
        return 0
    for item in result["results"]:  # type: ignore[union-attr]
        print(
            f"{item['rank']}. [{item['confidence']:.3f}] {item['line_range']} "
            f"({item['language']} {item['kind']} {item['name']})"
        )
        print(f"   sha={item['blob_sha'][:12]} | {item['signature']}")
        if item["permalink"]:
            print(f"   {item['permalink']}")
    return 0


def _cmd_verify(args: argparse.Namespace) -> int:
    index_path = Path(args.index) if args.index else (Path(args.repo) / DEFAULT_INDEX_FILE)
    index = load_index(index_path)
    report = verify_index(index, repo_root=args.repo)
    if args.json:
        print(json.dumps(report, indent=2))
    else:
        status = "VERIFIED" if report["ok"] else "DRIFT DETECTED"
        print(
            f"{status}: {report['verified']}/{report['total_symbols']} verified, "
            f"{report['drifted']} drifted, {report['missing']} missing"
        )
        for issue in report["issues"]:  # type: ignore[union-attr]
            print(f"  [{issue['status'].upper()}] {issue['line_range']} — {issue['reason']}")
    return 0 if report["ok"] else 1


def _cmd_serve_mcp(args: argparse.Namespace) -> int:
    server = LineproofMCPServer(repo_root=args.repo)
    server.serve_stdio()
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="lineproof",
        description="Citation-verified Python/TypeScript codebase QA CLI and MCP server.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_idx = sub.add_parser("index", help="Index a local repository.")
    p_idx.add_argument("repo", help="Path to local repository.")
    p_idx.add_argument("--out", help="Output index JSON path.")
    p_idx.set_defaults(func=_cmd_index)

    p_search = sub.add_parser("search", help="Search code in English or Hinglish.")
    p_search.add_argument("query", help="Search query.")
    p_search.add_argument("--repo", default=".", help="Path to repository.")
    p_search.add_argument("--index", help="Optional prebuilt index JSON path.")
    p_search.add_argument("-k", type=_parse_positive_int, default=5)
    p_search.add_argument("--threshold", type=_parse_threshold, default=0.35)
    p_search.add_argument("--json", action="store_true")
    p_search.set_defaults(func=_cmd_search)

    p_ver = sub.add_parser("verify", help="Detect drifted or missing citations.")
    p_ver.add_argument("--repo", default=".", help="Path to repository.")
    p_ver.add_argument("--index", help="Path to saved index JSON.")
    p_ver.add_argument("--json", action="store_true")
    p_ver.set_defaults(func=_cmd_verify)

    p_mcp = sub.add_parser("serve-mcp", help="Run the MCP JSON-RPC 2.0 server over stdio.")
    p_mcp.add_argument("--repo", help="Optional repository path to index on startup.")
    p_mcp.set_defaults(func=_cmd_serve_mcp)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    sys.exit(main())
