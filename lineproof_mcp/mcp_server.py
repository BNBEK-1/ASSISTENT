"""MCP server over standard input and output. Uses only the standard library."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any, TextIO

from . import __version__
from .git_utils import compute_blob_sha
from .indexer import LineproofIndexError, index_repository, snapshot, verify_index
from .parsers import detect_language, read_lines
from .search import DEFAULT_THRESHOLD, HybridCodeSearch
from .types import RepoIndex

PROTOCOL_VERSIONS = ("2025-06-18", "2025-03-26", "2024-11-05")
MAX_LINES = 400


class ToolError(ValueError):
    """A bad request that the client can correct."""


def _tool(name: str, description: str, properties: dict[str, Any], required: list[str]) -> dict[str, Any]:
    return {"name": name, "description": description,
            "inputSchema": {"type": "object", "properties": properties, "required": required}}


TOOLS = [
    _tool("index_repository", "Index the Python, TypeScript and JavaScript files of a local repository. "
          "Files that git ignores are left out.",
          {"repo_path": {"type": "string", "description": "Path to the local repository."}}, ["repo_path"]),
    _tool("search_code", "Search the indexed code in English or Hinglish. Returns exact file:start-end citations "
          "from the files as they are now, or abstains when the code does not cover the question.",
          {"query": {"type": "string"},
           "k": {"type": "integer", "default": 5, "minimum": 1, "maximum": 20},
           "threshold": {"type": "number", "default": DEFAULT_THRESHOLD, "minimum": 0, "maximum": 1}}, ["query"]),
    _tool("verify_citations", "Check the citations given so far against the files on disk. "
          "Reports code that moved, changed or is missing.", {}, []),
    _tool("get_symbol_lines", f"Read up to {MAX_LINES} lines of an indexed file, with its current Git blob hash.",
          {"path": {"type": "string", "description": "Path as shown in search results."},
           "start_line": {"type": "integer", "minimum": 1},
           "end_line": {"type": "integer", "minimum": 1}}, ["path", "start_line", "end_line"]),
]


def _text(arguments: dict[str, Any], name: str) -> str:
    value = arguments.get(name)
    if not isinstance(value, str) or not value.strip():
        raise ToolError(f"'{name}' must be non-empty text.")
    return value.strip()


def _number(arguments: dict[str, Any], name: str, default: float | None, low: float, high: float, kind: type) -> Any:
    value = arguments.get(name, default)
    allowed = (int, float) if kind is float else int
    if isinstance(value, bool) or not isinstance(value, allowed) or not low <= value <= high:
        raise ToolError(f"'{name}' must be a number from {low} to {high}.")
    return kind(value)


class LineproofMCPServer:
    def __init__(self, repo_root: str | Path | None = None) -> None:
        self._index: RepoIndex | None = None
        self._search: HybridCodeSearch | None = None
        self._snapshot: tuple = ()
        self._cited: dict[str, Any] = {}  # citations handed out, kept after the files change
        if repo_root is not None:
            self._load(Path(repo_root))

    def _load(self, root: Path) -> RepoIndex:
        index = index_repository(root)
        if self._index is None or self._index.repo_root != index.repo_root:
            self._cited = {}
        self._snapshot = snapshot(Path(index.repo_root))
        self._index, self._search = index, HybridCodeSearch(index)
        return index

    def _fresh_index(self) -> RepoIndex:
        """Return an index of the files as they are now, rebuilding it when one has changed."""
        if self._index is None:
            raise ToolError("No repository indexed yet. Call 'index_repository' first.")
        root = Path(self._index.repo_root)
        return self._index if snapshot(root) == self._snapshot else self._load(root)

    def call_tool(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        if name == "index_repository":
            index = self._load(Path(_text(arguments, "repo_path")))
            languages: dict[str, int] = {}
            for item in index.symbols:
                languages[item.language] = languages.get(item.language, 0) + 1
            return {"repo_root": index.repo_root, "commit_sha": index.commit_sha, "remote_url": index.remote_url,
                    "symbol_count": len(index.symbols), "languages": languages, "skipped": index.skipped}

        if name == "search_code":
            query = _text(arguments, "query")
            limit = _number(arguments, "k", 5, 1, 20, int)
            threshold = _number(arguments, "threshold", DEFAULT_THRESHOLD, 0, 1, float)
            index = self._fresh_index()
            assert self._search is not None
            reply = self._search.search(query, k=limit, threshold=threshold)
            given = {row["id"] for row in reply["results"]}  # type: ignore[union-attr, index]
            for item in index.symbols:
                if item.id in given:
                    self._cited[f"{item.id}:{item.snippet_sha}"] = item
            return reply

        if name == "verify_citations":
            if self._index is None:
                raise ToolError("No repository indexed yet. Call 'index_repository' first.")
            index = self._index
            return verify_index(RepoIndex(index.repo_root, index.commit_sha, index.remote_url, list(self._cited.values())))

        if name == "get_symbol_lines":
            path = _text(arguments, "path").replace("\\", "/")
            start = _number(arguments, "start_line", None, 1, 10**9, int)
            end = _number(arguments, "end_line", None, start, 10**9, int)
            index = self._fresh_index()
            # Only indexed source files can be read, which keeps .env files and paths outside the repository out.
            if path not in {item.path for item in index.symbols}:
                raise ToolError(f"Not an indexed file: {path}")
            raw = (Path(index.repo_root) / path).read_bytes()
            lines = read_lines(raw, detect_language(Path(path)) or "")
            if start > len(lines):
                raise ToolError(f"{path} has {len(lines)} lines.")
            end = min(end, len(lines), start + MAX_LINES - 1)
            return {"path": path, "start_line": start, "end_line": end, "total_lines": len(lines),
                    "blob_sha": compute_blob_sha(raw), "content": "\n".join(lines[start - 1:end])}

        raise ToolError(f"Unknown tool: {name}")

    def handle_message(self, message: Any) -> dict[str, Any] | None:
        def reply(**body: Any) -> dict[str, Any]:
            return {"jsonrpc": "2.0", "id": message_id, **body}

        message_id = None
        if not isinstance(message, dict) or not isinstance(message.get("method"), str):
            if isinstance(message, dict) and ("result" in message or "error" in message):
                return None  # an answer to something this server never asks
            return reply(error={"code": -32600, "message": "Invalid Request"})
        if "id" not in message:
            return None  # notifications expect no answer
        message_id, method = message["id"], message["method"]
        params = message.get("params") or {}
        if not isinstance(params, dict):
            return reply(error={"code": -32602, "message": "params must be an object"})

        if method == "initialize":
            wanted = params.get("protocolVersion")
            return reply(result={
                "protocolVersion": wanted if wanted in PROTOCOL_VERSIONS else PROTOCOL_VERSIONS[0],
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "lineproof-mcp", "version": __version__},
            })
        if method == "ping":
            return reply(result={})
        if method == "tools/list":
            return reply(result={"tools": TOOLS})
        if method == "tools/call":
            arguments = params.get("arguments") or {}
            failed = False
            try:
                if not isinstance(arguments, dict):
                    raise ToolError("arguments must be an object.")
                payload = self.call_tool(str(params.get("name", "")), arguments)
            except (ToolError, LineproofIndexError, OSError) as problem:
                payload, failed = {"error": str(problem)}, True
            except Exception as problem:  # one bad file must not stop the server
                print(f"lineproof: {type(problem).__name__}: {problem}", file=sys.stderr)
                payload, failed = {"error": f"Unexpected {type(problem).__name__}. See the server log."}, True
            text = json.dumps(payload, indent=1, ensure_ascii=False)
            return reply(result={"content": [{"type": "text", "text": text}], "isError": failed})
        return reply(error={"code": -32601, "message": f"Method not found: {method}"})

    def serve_stdio(self, stdin: TextIO | None = None, stdout: TextIO | None = None) -> None:
        source, out = stdin or sys.stdin, stdout or sys.stdout
        for stream in (source, out):
            if hasattr(stream, "reconfigure"):  # Windows would otherwise use its own code page and break Hindi
                stream.reconfigure(encoding="utf-8", newline="\n")
        for line in source:
            if not line.strip():
                continue
            try:
                answer = self.handle_message(json.loads(line))
            except json.JSONDecodeError:
                answer = {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}}
            if answer is not None:
                out.write(json.dumps(answer) + "\n")
                out.flush()
