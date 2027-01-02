"""Index a local repository, and check that saved citations still hold."""

from __future__ import annotations

import json
import os
from dataclasses import replace
from pathlib import Path

from .git_utils import GithubLinks, compute_blob_sha, compute_snippet_sha, get_commit_sha, get_remote_url, list_git_files
from .parsers import detect_language, parse_source_file, read_lines
from .types import CodeSymbol, RepoIndex

MAX_FILE_BYTES = 512_000
IGNORED_DIRS = frozenset({
    ".git", ".hg", ".svn", ".venv", "venv", "node_modules", "__pycache__",
    "dist", "build", ".next", ".lineproof", "coverage", ".pytest_cache",
})


class LineproofIndexError(ValueError):
    """A problem with an index that the user can act on."""


def source_files(root: Path) -> list[str]:
    """List Python, TypeScript and JavaScript files that git does not ignore. Links are left out."""
    listed = list_git_files(root)
    if listed is None:
        listed = []
        for folder, folders, names in os.walk(root):
            folders[:] = [name for name in folders if name not in IGNORED_DIRS]
            listed += [(Path(folder) / name).relative_to(root).as_posix() for name in names]
    return sorted(
        path for path in listed
        if detect_language(Path(path)) and not IGNORED_DIRS.intersection(Path(path).parts)
        and (root / path).is_file() and not (root / path).is_symlink()
    )


def snapshot(root: Path) -> tuple:
    """A cheap fingerprint that changes when a source file is added, edited or removed, or HEAD moves."""
    rows = []
    for path in source_files(root):
        stat = (root / path).stat()
        rows.append((path, stat.st_mtime_ns, stat.st_size))
    return (get_commit_sha(root), *rows)


def index_repository(repo_root: str | Path) -> RepoIndex:
    root = Path(repo_root).expanduser().resolve()
    if not root.is_dir():
        raise LineproofIndexError(f"Repository folder not found: {root}")
    commit_sha, remote_url = get_commit_sha(root), get_remote_url(root)
    links = GithubLinks(root, commit_sha, remote_url)
    symbols: list[CodeSymbol] = []
    skipped = []
    for path in source_files(root):
        raw = (root / path).read_bytes()
        if len(raw) > MAX_FILE_BYTES:
            skipped.append({"path": path, "reason": "larger than 500 KB"})
            continue
        try:
            found = parse_source_file(path, raw, detect_language(Path(path)) or "")
        except (UnicodeDecodeError, SyntaxError, LookupError):
            skipped.append({"path": path, "reason": "unknown text encoding"})
            continue
        if links.has(path, raw):
            found = [replace(item, permalink=links.link(path, item.start_line, item.end_line)) for item in found]
        symbols.extend(found)
    return RepoIndex(str(root), commit_sha, remote_url, symbols, skipped)


def save_index(index: RepoIndex, out_path: str | Path) -> Path:
    dest = Path(out_path)
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.parent.name == ".lineproof":
        (dest.parent / ".gitignore").write_text("*\n", encoding="utf-8")
    dest.write_text(json.dumps(index.to_dict(), indent=1), encoding="utf-8")
    return dest


def load_index(index_path: str | Path) -> RepoIndex:
    try:
        return RepoIndex.from_dict(json.loads(Path(index_path).read_text(encoding="utf-8")))
    except FileNotFoundError:
        raise LineproofIndexError(f"No index at {index_path}. Create one with: lineproof index <folder>") from None
    except (ValueError, KeyError, TypeError):
        raise LineproofIndexError(f"{index_path} is not a readable Lineproof index. Build it again.") from None


def _find_moved(lines: list[str], item: CodeSymbol) -> int | None:
    """Return the new first line when the exact text now sits in one other place."""
    wanted = item.source.split("\n")
    places = [at for at, line in enumerate(lines) if line == wanted[0] and lines[at:at + len(wanted)] == wanted]
    return places[0] + 1 if len(places) == 1 else None


def verify_index(index: RepoIndex, *, repo_root: str | Path | None = None) -> dict[str, object]:
    """Compare every citation with the files on disk."""
    root = Path(repo_root or index.repo_root).expanduser().resolve()
    if not root.is_dir():
        raise LineproofIndexError(f"Repository folder not found: {root}")
    counts = dict.fromkeys(("verified", "moved", "drifted", "missing"), 0)
    issues = []
    files: dict[str, tuple[str, list[str]] | None] = {}
    for item in index.symbols:
        if item.path not in files:
            try:
                raw = (root / item.path).read_bytes()
                files[item.path] = compute_blob_sha(raw), read_lines(raw, item.language)
            except (OSError, UnicodeDecodeError, SyntaxError, LookupError):
                files[item.path] = None
        file = files[item.path]
        moved = None
        if file is None:
            status, reason = "missing", "The file is gone or cannot be read."
        elif file[0] == item.blob_sha or compute_snippet_sha(
            "\n".join(file[1][item.start_line - 1:item.end_line])
        ) == item.snippet_sha:
            status, reason = "verified", ""
        else:
            moved = _find_moved(file[1], item)
            status = "moved" if moved else "drifted"
            reason = f"The same code now starts on line {moved}." if moved else "The cited code changed."
        counts[status] += 1
        if status != "verified":
            issues.append({
                "id": item.id, "path": item.path, "line_range": item.line_range, "status": status, "reason": reason,
                "expected_blob_sha": item.blob_sha, "actual_blob_sha": file[0] if file else None,
            })
    return {"commit_sha": index.commit_sha, "total_symbols": len(index.symbols), **counts,
            "ok": not issues, "issues": issues}
