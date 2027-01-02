"""Repository indexing, persistence, and git SHA drift/staleness verification."""

from __future__ import annotations

import json
from pathlib import Path

from .git_utils import compute_blob_sha, compute_snippet_sha, get_commit_sha, get_remote_url
from .parsers import detect_language, parse_source_file
from .types import CodeSymbol, DriftIssue, RepoIndex

IGNORED_DIRS: frozenset[str] = frozenset(
    {
        ".git", ".hg", ".svn", ".venv", "venv", "node_modules", "__pycache__",
        "dist", "build", ".next", ".lineproof", "coverage", ".pytest_cache",
    }
)


def index_repository(repo_root: str | Path, *, max_file_bytes: int = 512_000) -> RepoIndex:
    root = Path(repo_root).resolve()
    if not root.is_dir():
        raise FileNotFoundError(f"Repository directory not found: {root}")

    symbols: list[CodeSymbol] = []
    for path in sorted(root.rglob("*")):
        if not path.is_file():
            continue
        if any(part in IGNORED_DIRS for part in path.relative_to(root).parts):
            continue
        lang = detect_language(path)
        if lang is None:
            continue
        if path.stat().st_size > max_file_bytes:
            continue
        rel_path = path.relative_to(root).as_posix()
        raw_bytes = path.read_bytes()
        symbols.extend(parse_source_file(rel_path, raw_bytes, lang))

    return RepoIndex(
        repo_root=str(root),
        commit_sha=get_commit_sha(root),
        remote_url=get_remote_url(root),
        symbols=symbols,
    )


def save_index(index: RepoIndex, out_path: str | Path) -> Path:
    dest = Path(out_path)
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(json.dumps(index.to_dict(), indent=2), encoding="utf-8")
    return dest


def load_index(index_path: str | Path) -> RepoIndex:
    data = json.loads(Path(index_path).read_text(encoding="utf-8"))
    return RepoIndex.from_dict(data)


def verify_index(index: RepoIndex, *, repo_root: str | Path | None = None) -> dict[str, object]:
    """Check every indexed symbol against disk blob SHA and cited line snippet SHA."""
    root = Path(repo_root or index.repo_root).resolve()
    issues: list[DriftIssue] = []
    verified = 0
    drifted = 0
    missing = 0

    for sym in index.symbols:
        file_path = root / sym.path
        line_range = f"{sym.path}:{sym.start_line}-{sym.end_line}"
        if not file_path.is_file():
            missing += 1
            issues.append(
                DriftIssue(
                    symbol_id=sym.id,
                    path=sym.path,
                    line_range=line_range,
                    status="missing",
                    expected_blob_sha=sym.blob_sha,
                    actual_blob_sha=None,
                    reason="File no longer exists.",
                )
            )
            continue

        raw_bytes = file_path.read_bytes()
        actual_blob = compute_blob_sha(raw_bytes)
        if actual_blob == sym.blob_sha:
            verified += 1
            continue

        # File changed — check if this exact cited snippet still matches its lines.
        lines = raw_bytes.decode("utf-8", errors="replace").splitlines()
        snippet = "\n".join(lines[sym.start_line - 1 : sym.end_line])
        if compute_snippet_sha(snippet) == sym.snippet_sha:
            verified += 1
            continue

        drifted += 1
        issues.append(
            DriftIssue(
                symbol_id=sym.id,
                path=sym.path,
                line_range=line_range,
                status="drifted",
                expected_blob_sha=sym.blob_sha,
                actual_blob_sha=actual_blob,
                reason="Cited lines changed since index commit.",
            )
        )

    return {
        "commit_sha": index.commit_sha,
        "total_symbols": len(index.symbols),
        "verified": verified,
        "drifted": drifted,
        "missing": missing,
        "ok": (drifted == 0 and missing == 0),
        "issues": [issue.to_dict() for issue in issues],
    }
