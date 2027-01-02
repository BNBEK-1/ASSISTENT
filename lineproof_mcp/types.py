"""Core dataclasses for indexed symbols, citations, and drift checks."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any


@dataclass(frozen=True)
class CodeSymbol:
    id: str
    path: str
    language: str  # python | typescript | javascript
    kind: str  # function | class | method | interface | type
    name: str
    start_line: int
    end_line: int
    blob_sha: str
    snippet_sha: str
    signature: str
    doc: str
    source: str
    parser: str  # ast | tree-sitter | ts-scanner

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> CodeSymbol:
        return cls(**data)


@dataclass(frozen=True)
class RepoIndex:
    repo_root: str
    commit_sha: str
    remote_url: str | None
    symbols: list[CodeSymbol]

    def to_dict(self) -> dict[str, Any]:
        return {
            "repo_root": self.repo_root,
            "commit_sha": self.commit_sha,
            "remote_url": self.remote_url,
            "symbols": [s.to_dict() for s in self.symbols],
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> RepoIndex:
        return cls(
            repo_root=str(data["repo_root"]),
            commit_sha=str(data["commit_sha"]),
            remote_url=data.get("remote_url"),
            symbols=[CodeSymbol.from_dict(s) for s in data.get("symbols", [])],
        )


@dataclass(frozen=True)
class CitationResult:
    symbol: CodeSymbol
    rank: int
    confidence: float
    raw_score: float
    term_coverage: float
    matched_terms: list[str]
    permalink: str | None

    def to_dict(self) -> dict[str, Any]:
        return {
            "rank": self.rank,
            "id": self.symbol.id,
            "path": self.symbol.path,
            "language": self.symbol.language,
            "kind": self.symbol.kind,
            "name": self.symbol.name,
            "start_line": self.symbol.start_line,
            "end_line": self.symbol.end_line,
            "line_range": f"{self.symbol.path}:{self.symbol.start_line}-{self.symbol.end_line}",
            "blob_sha": self.symbol.blob_sha,
            "snippet_sha": self.symbol.snippet_sha,
            "signature": self.symbol.signature,
            "confidence": round(self.confidence, 4),
            "raw_score": round(self.raw_score, 4),
            "term_coverage": round(self.term_coverage, 4),
            "matched_terms": self.matched_terms,
            "permalink": self.permalink,
            "parser": self.symbol.parser,
        }


@dataclass(frozen=True)
class DriftIssue:
    symbol_id: str
    path: str
    line_range: str
    status: str  # verified | drifted | missing
    expected_blob_sha: str
    actual_blob_sha: str | None
    reason: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)
