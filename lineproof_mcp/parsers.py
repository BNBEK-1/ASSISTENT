"""Split source files into citable sections with exact line ranges."""

from __future__ import annotations

import re
from functools import lru_cache
from pathlib import Path

from lineproof import decode_lines, find_chunks

from .git_utils import compute_blob_sha, compute_snippet_sha
from .scanner import INSIDE_TEMPLATE, blank_literals, find_declarations
from .types import CodeSymbol

LANGUAGES = {
    ".py": "python",
    **dict.fromkeys((".ts", ".tsx", ".mts", ".cts"), "typescript"),
    **dict.fromkeys((".js", ".jsx", ".mjs", ".cjs"), "javascript"),
}
MAX_LOOSE_LINES = 40


def detect_language(path: Path) -> str | None:
    return LANGUAGES.get(path.suffix.lower())


def read_lines(raw: bytes, language: str) -> list[str]:
    """Split a file where its language and GitHub count lines. Raises UnicodeDecodeError or SyntaxError."""
    if language == "python":
        return decode_lines(raw)
    return re.split(r"\r\n|\r|\n", raw.decode("utf-8-sig"))


def _comment_above(lines: list[str], start: int) -> str:
    """Return the comment directly above a 1-based line."""
    at, block = start - 2, []
    if at >= 0 and lines[at].strip().endswith("*/"):
        while at >= 0:
            block.append(lines[at])
            if "/*" in lines[at]:
                break
            at -= 1
    else:
        while at >= 0 and lines[at].strip().startswith("//"):
            block.append(lines[at])
            at -= 1
    return " ".join(filter(None, (line.strip().strip("/*").strip() for line in reversed(block))))


def _script_sections(lines: list[str]) -> list[dict]:
    text = "\n".join(lines)
    code = blank_literals(text)
    sections = []
    taken: set[int] = set()
    for item in find_declarations(code):
        start = text.count("\n", 0, item.start) + 1
        end = text.count("\n", 0, max(item.start, item.end - 1)) + 1
        sections.append({"kind": item.kind, "name": item.name, "start": start, "end": end, "def": start,
                         "doc": _comment_above(lines, start)})
        taken.update(range(start, end + 1))

    # Everything else, such as imports, route handlers and test blocks, stays searchable as plain sections.
    run: list[int] = []

    def flush() -> None:
        while run and not text_lines[run[-1] - 1].strip():
            run.pop()
        if run:
            sections.append({"kind": "top-level", "name": "", "start": run[0], "end": run[-1], "def": run[0], "doc": ""})
        run.clear()

    text_lines = code.replace(INSIDE_TEMPLATE, "\n").split("\n")
    for number, line in enumerate(text_lines, start=1):
        if number in taken or len(run) == MAX_LOOSE_LINES:
            flush()
        if number not in taken and (run or line.strip()):
            run.append(number)
    flush()
    return sorted(sections, key=lambda section: (section["start"], -section["end"]))


@lru_cache(maxsize=10_000)
def parse_source_file(rel_path: str, raw: bytes, language: str) -> tuple[CodeSymbol, ...]:
    """Return the sections of one file. Unchanged files are not parsed again."""
    lines = read_lines(raw, language)
    if language == "python":
        sections = [{**chunk, "name": f"{chunk['parent']}.{chunk['name']}" if chunk["parent"] else chunk["name"]}
                    for chunk in find_chunks(lines)[0]]
    else:
        sections = _script_sections(lines)

    blob_sha = compute_blob_sha(raw)
    symbols = []
    for section in sections:
        source = "\n".join(lines[section["start"] - 1:section["end"]])
        if not source.strip():
            continue
        symbols.append(CodeSymbol(
            id=f"{rel_path}:{section['name'] or section['kind']}:{section['start']}",
            path=rel_path,
            language=language,
            kind=section["kind"],
            name=section["name"],
            start_line=section["start"],
            end_line=section["end"],
            blob_sha=blob_sha,
            snippet_sha=compute_snippet_sha(source),
            signature=lines[section["def"] - 1].strip()[:180],
            doc=section["doc"],
            source=source,
        ))
    return tuple(symbols)
