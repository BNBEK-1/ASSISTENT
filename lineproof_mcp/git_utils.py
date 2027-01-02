"""Git hashes, file listing and GitHub links."""

from __future__ import annotations

import hashlib
import re
import subprocess
from pathlib import Path
from urllib.parse import quote


def compute_blob_sha(data: bytes) -> str:
    """Compute the Git blob hash of a file without running git."""
    return hashlib.sha1(f"blob {len(data)}\0".encode("ascii") + data).hexdigest()


def compute_snippet_sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", "replace")).hexdigest()[:16]


def run_git(root: Path, *args: str) -> str | None:
    """Return git's output, or None when git is missing or the command fails."""
    try:
        done = subprocess.run(["git", "-C", str(root), *args], capture_output=True, check=True, timeout=30)
    except (OSError, subprocess.SubprocessError):
        return None
    return done.stdout.decode("utf-8", "surrogateescape")


def list_git_files(root: Path) -> list[str] | None:
    """List tracked and new files, leaving out everything in .gitignore. None outside a git repository."""
    listed = run_git(root, "ls-files", "-z", "--cached", "--others", "--exclude-standard")
    return None if listed is None else sorted(set(filter(None, listed.split("\0"))))


def get_commit_sha(root: Path) -> str:
    """Return the HEAD commit, or 'worktree' outside a git repository."""
    return (run_git(root, "rev-parse", "HEAD") or "").strip() or "worktree"


def get_remote_url(root: Path) -> str | None:
    """Return https://github.com/owner/repo when origin points to GitHub."""
    raw = (run_git(root, "config", "--get", "remote.origin.url") or "").strip()
    match = re.fullmatch(r"(?:git@github\.com:|ssh://git@github\.com/|https://github\.com/)([^/]+)/(.+?)(?:\.git)?/?", raw)
    return f"https://github.com/{match[1]}/{match[2]}" if match else None


class GithubLinks:
    """Builds links pinned to HEAD, only for files whose content at HEAD is what was indexed."""

    def __init__(self, root: Path, commit_sha: str, remote_url: str | None) -> None:
        self.base = ""
        self.blobs: dict[str, str] = {}
        # A commit that is on no remote branch would give a link that opens an error page.
        if not remote_url or commit_sha == "worktree" or not (run_git(root, "branch", "-r", "--contains", commit_sha) or "").strip():
            return
        prefix = (run_git(root, "rev-parse", "--show-prefix") or "").strip()
        self.base = f"{remote_url}/blob/{commit_sha}/{prefix}"
        for row in (run_git(root, "ls-tree", "-r", "-z", commit_sha, ".") or "").split("\0"):
            if row:
                info, path = row.split("\t", 1)
                self.blobs[path] = info.split()[2]

    def has(self, path: str, raw: bytes) -> bool:
        # Git on Windows may check files out with CRLF. The line numbers stay the same.
        return bool(self.base) and self.blobs.get(path) in {
            compute_blob_sha(raw), compute_blob_sha(raw.replace(b"\r\n", b"\n")),
        }

    def link(self, path: str, start: int, end: int) -> str:
        lines = f"#L{start}" if start == end else f"#L{start}-L{end}"
        return f"{self.base}{quote(path)}{lines}"
