"""Data stored in an index."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any


@dataclass(frozen=True)
class CodeSymbol:
    """One citable section: a function, class, method, type, or a run of other top-level code."""

    id: str
    path: str
    language: str
    kind: str
    name: str
    start_line: int
    end_line: int
    blob_sha: str
    snippet_sha: str
    signature: str
    doc: str
    source: str
    permalink: str | None = None

    @property
    def line_range(self) -> str:
        return f"{self.path}:{self.start_line}-{self.end_line}"


@dataclass(frozen=True)
class RepoIndex:
    repo_root: str
    commit_sha: str
    remote_url: str | None
    symbols: list[CodeSymbol]
    skipped: list[dict[str, str]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> RepoIndex:
        return cls(**{**data, "symbols": [CodeSymbol(**row) for row in data["symbols"]]})
