"""Lineproof: index a Python repository so every search result points to exact, checked lines.

Usage:
  python lineproof.py index https://github.com/owner/repo [--ref BRANCH]
  python lineproof.py verify            re-check every saved index against its commit
  python lineproof.py serve [--port N]  open the search page locally

Uses only the standard library and git. Repository code is read, never run:
files come straight from git objects, so nothing is checked out or imported.
"""
from __future__ import annotations

import argparse
import ast
import functools
import hashlib
import http.server
import io
import json
import re
import subprocess
import sys
import tempfile
import tokenize
import warnings
from pathlib import Path

WEB = Path(__file__).resolve().parent / "web"
DATA = WEB / "data"
MAX_FILE_BYTES = 500_000
MAX_FILES = 2_000
FALLBACK_LINES = 40
GITHUB_URL = re.compile(
    r"https://github\.com/([A-Za-z0-9][A-Za-z0-9-]*)/([A-Za-z0-9._-]+?)(?:\.git)?/?"
)


class LineproofError(Exception):
    """A problem the user can act on."""


# ---------- reading from git ----------

def parse_github_url(url: str) -> tuple[str, str]:
    match = GITHUB_URL.fullmatch(url.strip())
    if not match or match[2] in {".", ".."}:
        raise LineproofError("Use a public repository URL like https://github.com/owner/repo")
    return match[1], match[2]


def git(*args: str, cwd: Path | None = None) -> bytes:
    try:
        done = subprocess.run(["git", *args], cwd=cwd, capture_output=True, timeout=300)
    except FileNotFoundError:
        raise LineproofError("git is not installed or not on PATH") from None
    except subprocess.TimeoutExpired:
        raise LineproofError("git took longer than 5 minutes; try a smaller repository") from None
    if done.returncode:
        raise LineproofError(f"git failed: {done.stderr.decode(errors='replace').strip()}")
    return done.stdout


def fetch_commit(url: str, ref: str, into: Path) -> str:
    """Fetch one commit into a bare repository and return its full SHA."""
    git("init", "-q", "--bare", str(into))
    git("-c", "credential.helper=", "-c", "core.askPass=", "fetch", "-q", "--depth", "1",
        "--no-tags", "--end-of-options", url, ref, cwd=into)
    return git("rev-parse", "FETCH_HEAD", cwd=into).decode().strip()


def python_blobs(repo: Path, commit: str) -> tuple[list[tuple[str, str]], list[dict]]:
    """Return [(path, blob sha)] for eligible Python files, plus what was skipped and why."""
    found, skipped = [], []
    for row in git("ls-tree", "-r", "-l", "-z", commit, cwd=repo).decode("utf-8", "replace").split("\0"):
        if not row:
            continue
        info, path = row.split("\t", 1)
        mode, _, sha, size = info.split()
        if not path.endswith(".py") or not mode.startswith("100"):  # skips links and submodules
            continue
        if int(size) > MAX_FILE_BYTES:
            skipped.append({"path": path, "reason": "larger than 500 KB"})
        else:
            found.append((path, sha))
    if len(found) > MAX_FILES:
        raise LineproofError(f"{len(found)} Python files; the limit is {MAX_FILES}")
    return found, skipped


def decode_lines(raw: bytes) -> list[str]:
    """Decode source the way Python does, split only where Python and GitHub count lines."""
    encoding, _ = tokenize.detect_encoding(io.BytesIO(raw).readline)
    return re.split(r"\r\n|\r|\n", raw.decode(encoding))


# ---------- finding symbols ----------

FUNCTIONS = (ast.FunctionDef, ast.AsyncFunctionDef)


def first_line(node: ast.AST) -> int:
    return min([node.lineno, *(d.lineno for d in getattr(node, "decorator_list", []))])


def find_chunks(lines: list[str]) -> tuple[list[dict], str | None]:
    """Split a file into functions, methods, classes and top-level code, with 1-based lines."""
    chunks: list[dict] = []

    def add(kind, name, start, end, parent="", line=None, doc=""):
        chunks.append({"kind": kind, "name": name, "parent": parent, "start": start, "end": end,
                       "def": line or start, "doc": doc})

    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            tree = ast.parse("\n".join(lines))
    except (SyntaxError, ValueError, RecursionError) as error:
        for start in range(1, len(lines) + 1, FALLBACK_LINES):
            add("text", "", start, min(start + FALLBACK_LINES - 1, len(lines)))
        return chunks, f"could not be parsed ({type(error).__name__}); indexed as plain text"

    def summary(node):
        return (ast.get_docstring(node) or "").strip().split("\n")[0]

    def visit_class(node, parent):
        qualified = f"{parent}.{node.name}" if parent else node.name
        members = [n for n in node.body if isinstance(n, (*FUNCTIONS, ast.ClassDef))]
        # Keep fields and docstring with the class; methods get their own chunks.
        head_end = max(node.lineno, first_line(members[0]) - 1) if members else node.end_lineno
        while head_end > node.lineno and not lines[head_end - 1].strip():
            head_end -= 1
        add("class", node.name, first_line(node), head_end, parent, node.lineno, summary(node))
        for member in members:
            if isinstance(member, ast.ClassDef):
                visit_class(member, qualified)
            else:
                add("method", member.name, first_line(member), member.end_lineno, qualified,
                    member.lineno, summary(member))

    run: list[ast.stmt] = []

    def flush():
        if run:
            add("top-level", "", run[0].lineno, run[-1].end_lineno)
            run.clear()

    for node in tree.body:
        if isinstance(node, FUNCTIONS):
            flush()
            add("function", node.name, first_line(node), node.end_lineno, "", node.lineno, summary(node))
        elif isinstance(node, ast.ClassDef):
            flush()
            visit_class(node, "")
        else:
            run.append(node)
    flush()
    return chunks, None


# ---------- building and checking an index ----------

def digest(lines: list[str], start: int, end: int) -> str:
    return hashlib.sha256("\n".join(lines[start - 1:end]).encode("utf-8", "replace")).hexdigest()


def read_about(repo: Path, commit: str) -> str:
    """First real paragraph of the README, as plain text."""
    names = git("ls-tree", "--name-only", "-z", commit, cwd=repo).decode("utf-8", "replace").split("\0")
    readme = next((n for n in names if n.lower() in {"readme.md", "readme.rst", "readme.txt", "readme"}), None)
    if not readme:
        return ""
    text = git("show", f"{commit}:{readme}", cwd=repo).decode("utf-8", "replace").replace("\r\n", "\n")
    text = re.sub(r"```.*?```|<!--.*?-->|<[^>]+>", "", text, flags=re.S)
    text = re.sub(r"!\[[^\]]*\]\([^)]*\)", "", text)
    text = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", text)
    for block in re.split(r"\n\s*\n", text):
        plain = " ".join(block.split())
        if len(plain) >= 40 and not re.match(r"[#*_>|=.\[-]", plain):
            return re.sub(r"[*`]", "", plain)[:600]
    return ""


def build_index(repo: Path, commit: str, name: str, url: str) -> dict:
    blobs, skipped = python_blobs(repo, commit)
    files, chunks = [], []
    for path, sha in blobs:
        try:
            lines = decode_lines(git("cat-file", "blob", sha, cwd=repo))
        except (SyntaxError, UnicodeDecodeError, LookupError):
            skipped.append({"path": path, "reason": "unknown text encoding"})
            continue
        found, warning = find_chunks(lines)
        files.append({"path": path, "blob": sha, "lines": lines, "warning": warning})
        for chunk in found:
            chunks.append({"file": len(files) - 1, **chunk,
                           "sha": digest(lines, chunk["start"], chunk["end"])})
    if not files:
        raise LineproofError("No readable Python files found in this repository")
    return {"version": 1, "repo": name, "url": url, "commit": commit,
            "about": read_about(repo, commit), "files": files, "chunks": chunks, "skipped": skipped}


def check_index(index: dict, repo: Path) -> list[str]:
    """Compare an index with the commit it claims to describe. Returns every problem found."""
    problems = []
    actual = dict(python_blobs(repo, index["commit"])[0])
    source = {}
    for number, file in enumerate(index["files"]):
        path = file["path"]
        if actual.get(path) != file["blob"]:
            problems.append(f"{path}: not this version in commit {index['commit'][:7]}")
            continue
        source[number] = decode_lines(git("cat-file", "blob", file["blob"], cwd=repo))
        if source[number] != file["lines"]:
            problems.append(f"{path}: saved text differs from the commit")
    for chunk in index["chunks"]:
        lines = source.get(chunk["file"])
        if lines is None:
            continue
        where = f"{index['files'][chunk['file']]['path']}:{chunk['start']}-{chunk['end']}"
        if not 1 <= chunk["start"] <= chunk["def"] <= chunk["end"] <= len(lines):
            problems.append(f"{where}: line range is outside the file")
        elif digest(lines, chunk["start"], chunk["end"]) != chunk["sha"]:
            problems.append(f"{where}: lines do not match the saved hash")
        elif chunk["name"] and not re.search(
                rf"\b(def|class)\s+{re.escape(chunk['name'])}\b", lines[chunk["def"] - 1]):
            problems.append(f"{where}: {chunk['name']} is not defined on line {chunk['def']}")
    return problems


def write_catalog() -> None:
    rows = []
    for path in sorted(DATA.glob("*__*.json")):
        index = json.loads(path.read_text("utf-8"))
        rows.append({"repo": index["repo"], "file": path.name,
                     "guide": (WEB / "guides" / path.name).exists()})
    (DATA / "catalog.json").write_text(json.dumps(rows, indent=1), "utf-8")


# ---------- commands ----------

def command_index(url: str, ref: str) -> None:
    owner, name = parse_github_url(url)
    clean_url = f"https://github.com/{owner}/{name}"
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        repo = Path(folder)
        commit = fetch_commit(clean_url, ref, repo)
        index = build_index(repo, commit, f"{owner}/{name}", clean_url)
        problems = check_index(index, repo)
    if problems:
        raise LineproofError("Index not saved, checks failed:\n  " + "\n  ".join(problems))
    DATA.mkdir(parents=True, exist_ok=True)
    (DATA / f"{owner}__{name}.json").write_text(
        json.dumps(index, ensure_ascii=False, separators=(",", ":")), "utf-8")
    write_catalog()
    print(f"Indexed {index['repo']} at {commit[:7]}: {len(index['files'])} files, "
          f"{len(index['chunks'])} code sections, all line ranges checked.")
    for file in index["files"]:
        if file["warning"]:
            print(f"  note: {file['path']} {file['warning']}")
    for item in index["skipped"]:
        print(f"  skipped: {item['path']} ({item['reason']})")


def command_verify() -> None:
    paths = sorted(DATA.glob("*__*.json"))
    if not paths:
        raise LineproofError("Nothing indexed yet")
    failed = False
    for path in paths:
        index = json.loads(path.read_text("utf-8"))
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
            fetch_commit(index["url"], index["commit"], Path(folder))
            problems = check_index(index, Path(folder))
        failed |= bool(problems)
        print(f"{'FAIL' if problems else 'PASS'} {index['repo']}: {len(index['chunks'])} sections")
        for problem in problems:
            print(f"  {problem}")
    if failed:
        raise LineproofError("Some saved lines do not match their commit")


def command_serve(port: int) -> None:
    class Handler(http.server.SimpleHTTPRequestHandler):
        extensions_map = {**http.server.SimpleHTTPRequestHandler.extensions_map,
                          ".js": "text/javascript"}

    handler = functools.partial(Handler, directory=str(WEB))
    with http.server.ThreadingHTTPServer(("127.0.0.1", port), handler) as server:
        print(f"Lineproof is running at http://127.0.0.1:{port}  (Ctrl+C to stop)", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


def main() -> int:
    parser = argparse.ArgumentParser(prog="lineproof", description="Search Python code with checked line numbers.")
    commands = parser.add_subparsers(dest="command", required=True)
    add = commands.add_parser("index", help="index a public GitHub repository")
    add.add_argument("url")
    add.add_argument("--ref", default="HEAD", help="branch, tag or commit")
    commands.add_parser("verify", help="re-check saved indexes against GitHub")
    serve = commands.add_parser("serve", help="open the search page locally")
    serve.add_argument("--port", type=int, default=8321)
    args = parser.parse_args()
    try:
        if args.command == "index":
            command_index(args.url, args.ref)
        elif args.command == "verify":
            command_verify()
        else:
            command_serve(args.port)
    except LineproofError as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
