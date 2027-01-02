"""Git commit, blob SHA, snippet hash, and permalink utilities."""

from __future__ import annotations

import hashlib
import re
import subprocess
from pathlib import Path


def compute_blob_sha(data: bytes) -> str:
    """Compute the exact Git SHA-1 blob object hash without spawning git."""
    header = f"blob {len(data)}\0".encode("ascii")
    return hashlib.sha1(header + data).hexdigest()  # noqa: S324 — required by Git format


def compute_snippet_sha(text: str) -> str:
    """Compute a short deterministic SHA-256 hash of a cited line snippet."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def _run_git(repo_root: Path, args: list[str]) -> str | None:
    try:
        proc = subprocess.run(
            ["git", "-C", str(repo_root), *args],
            capture_output=True,
            text=True,
            check=True,
            timeout=10,
        )
    except (FileNotFoundError, subprocess.SubprocessError):
        return None
    out = proc.stdout.strip()
    return out or None


def get_commit_sha(repo_root: Path) -> str:
    """Return the current HEAD commit SHA, or 'worktree' when not a git repo."""
    return _run_git(repo_root, ["rev-parse", "HEAD"]) or "worktree"


def get_remote_url(repo_root: Path) -> str | None:
    """Return the normalized https://github.com/owner/repo URL if configured."""
    raw = _run_git(repo_root, ["config", "--get", "remote.origin.url"])
    if not raw:
        return None
    ssh_match = re.match(r"^git@github\.com:([^/]+)/(.+?)(?:\.git)?$", raw)
    if ssh_match:
        return f"https://github.com/{ssh_match.group(1)}/{ssh_match.group(2)}"
    https_match = re.match(r"^https://github\.com/([^/]+)/(.+?)(?:\.git)?$", raw)
    if https_match:
        return f"https://github.com/{https_match.group(1)}/{https_match.group(2)}"
    return None


def build_github_permalink(
    remote_url: str | None,
    commit_sha: str,
    rel_path: str,
    start_line: int,
    end_line: int,
) -> str | None:
    """Build a commit-pinned GitHub line-range URL."""
    if not remote_url or commit_sha == "worktree":
        return None
    posix_path = rel_path.replace("\\", "/").lstrip("/")
    if start_line == end_line:
        return f"{remote_url}/blob/{commit_sha}/{posix_path}#L{start_line}"
    return f"{remote_url}/blob/{commit_sha}/{posix_path}#L{start_line}-L{end_line}"
