"""Zero-dependency JSON-RPC 2.0 MCP server over stdio for Lineproof."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any, TextIO

from . import __version__
from .git_utils import compute_blob_sha
from .indexer import index_repository, verify_index
from .search import HybridCodeSearch
from .types import RepoIndex

MCP_PROTOCOL_VERSION = "2024-11-05"

TOOLS: list[dict[str, Any]] = [
    {
        "name": "index_repository",
        "description": "Index Python, TypeScript, and JavaScript symbols in a local repository with git blob/commit SHA hashes.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "repo_path": {"type": "string", "description": "Absolute or relative path to the local repository."}
            },
            "required": ["repo_path"],
        },
    },
    {
        "name": "search_code",
        "description": "Search indexed code in Hinglish or English using hybrid BM25 + char n-gram RRF. Returns commit-SHA verified file:start-end citations or abstains.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "English or Hinglish search query."},
                "k": {"type": "integer", "default": 5, "minimum": 1, "maximum": 20},
                "threshold": {"type": "number", "default": 0.35, "minimum": 0.0, "maximum": 1.0},
            },
            "required": ["query"],
        },
    },
    {
        "name": "verify_citations",
        "description": "Check all indexed symbols against disk blob SHA and snippet SHA to detect drifted or missing citations.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "repo_path": {"type": "string", "description": "Optional override path to verify against."}
            },
        },
    },
    {
        "name": "get_symbol_lines",
        "description": "Read exact 1-indexed line range from an indexed repository file along with its current Git blob SHA.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "Relative POSIX path inside the indexed repository."},
                "start_line": {"type": "integer", "minimum": 1},
                "end_line": {"type": "integer", "minimum": 1},
            },
            "required": ["path", "start_line", "end_line"],
        },
    },
]


class LineproofMCPServer:
    """Handles MCP initialize, tools/list, and tools/call over JSON-RPC 2.0."""

    def __init__(self, repo_root: str | Path | None = None) -> None:
        self._index: RepoIndex | None = None
        self._search: HybridCodeSearch | None = None
        if repo_root is not None:
            self._load_repo(Path(repo_root))

    def _load_repo(self, repo_root: Path) -> RepoIndex:
        self._index = index_repository(repo_root)
        self._search = HybridCodeSearch(self._index)
        return self._index

    def _require_index(self) -> RepoIndex:
        if self._index is None:
            raise ValueError("No repository indexed yet. Call 'index_repository' first.")
        return self._index

    def call_tool(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        if name == "index_repository":
            repo_path = str(arguments.get("repo_path", "")).strip()
            if not repo_path:
                raise ValueError("'repo_path' is required.")
            idx = self._load_repo(Path(repo_path))
            langs: dict[str, int] = {}
            for sym in idx.symbols:
                langs[sym.language] = langs.get(sym.language, 0) + 1
            return {
                "repo_root": idx.repo_root,
                "commit_sha": idx.commit_sha,
                "remote_url": idx.remote_url,
                "symbol_count": len(idx.symbols),
                "languages": langs,
            }

        if name == "search_code":
            self._require_index()
            assert self._search is not None
            query = str(arguments.get("query", "")).strip()
            if not query:
                raise ValueError("'query' is required.")
            k = max(1, min(20, int(arguments.get("k", 5))))
            threshold = max(0.0, min(1.0, float(arguments.get("threshold", 0.35))))
            return self._search.search(query, k=k, threshold=threshold)

        if name == "verify_citations":
            idx = self._require_index()
            override = arguments.get("repo_path")
            return verify_index(idx, repo_root=Path(override) if override else None)

        if name == "get_symbol_lines":
            idx = self._require_index()
            rel = str(arguments.get("path", "")).strip().lstrip("/\\")
            start = int(arguments.get("start_line", 1))
            end = int(arguments.get("end_line", start))
            if not rel or start < 1 or end < start:
                raise ValueError("Invalid path or line range.")
            root = Path(idx.repo_root).resolve()
            target = (root / rel).resolve()
            if not target.is_relative_to(root):
                raise ValueError("Path escapes indexed repository root.")
            if not target.is_file():
                raise FileNotFoundError(f"File not found: {rel}")
            raw = target.read_bytes()
            lines = raw.decode("utf-8", errors="replace").splitlines()
            clipped_end = min(len(lines), end)
            return {
                "path": rel.replace("\\", "/"),
                "start_line": start,
                "end_line": clipped_end,
                "blob_sha": compute_blob_sha(raw),
                "content": "\n".join(lines[start - 1 : clipped_end]),
            }

        raise ValueError(f"Unknown tool: {name}")

    def handle_message(self, message: dict[str, Any]) -> dict[str, Any] | None:
        method = message.get("method")
        msg_id = message.get("id")
        params = message.get("params") or {}

        # Notifications carry no id and expect no response.
        if msg_id is None:
            return None

        if method == "initialize":
            return {
                "jsonrpc": "2.0",
                "id": msg_id,
                "result": {
                    "protocolVersion": MCP_PROTOCOL_VERSION,
                    "capabilities": {"tools": {}},
                    "serverInfo": {"name": "lineproof-mcp", "version": __version__},
                },
            }

        if method == "ping":
            return {"jsonrpc": "2.0", "id": msg_id, "result": {}}

        if method == "tools/list":
            return {"jsonrpc": "2.0", "id": msg_id, "result": {"tools": TOOLS}}

        if method == "tools/call":
            tool_name = str(params.get("name", ""))
            arguments = params.get("arguments") or {}
            try:
                payload = self.call_tool(tool_name, arguments)
                return {
                    "jsonrpc": "2.0",
                    "id": msg_id,
                    "result": {
                        "content": [{"type": "text", "text": json.dumps(payload, indent=2)}],
                        "isError": False,
                    },
                }
            except (ValueError, FileNotFoundError) as exc:
                return {
                    "jsonrpc": "2.0",
                    "id": msg_id,
                    "result": {
                        "content": [{"type": "text", "text": json.dumps({"error": str(exc)})}],
                        "isError": True,
                    },
                }

        return {
            "jsonrpc": "2.0",
            "id": msg_id,
            "error": {"code": -32601, "message": f"Method not found: {method}"},
        }

    def serve_stdio(self, stdin: TextIO = sys.stdin, stdout: TextIO = sys.stdout) -> None:
        for line in stdin:
            raw = line.strip()
            if not raw:
                continue
            try:
                message = json.loads(raw)
            except json.JSONDecodeError:
                err = {
                    "jsonrpc": "2.0",
                    "id": None,
                    "error": {"code": -32700, "message": "Parse error"},
                }
                stdout.write(json.dumps(err) + "\n")
                stdout.flush()
                continue

            response = self.handle_message(message)
            if response is not None:
                stdout.write(json.dumps(response) + "\n")
                stdout.flush()
