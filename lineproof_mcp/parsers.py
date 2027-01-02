"""Symbol extraction for Python (ast) and TypeScript/JavaScript (optional tree-sitter + scanner)."""

from __future__ import annotations

import ast
import importlib.util
import re
from pathlib import Path

from .git_utils import compute_blob_sha, compute_snippet_sha
from .types import CodeSymbol

PY_EXTS = {".py"}
TS_EXTS = {".ts", ".tsx", ".mts", ".cts"}
JS_EXTS = {".js", ".jsx", ".mjs", ".cjs"}

_TS_DECL_RE = re.compile(
    r"^\s*(?:export\s+(?:default\s+)?)?"
    r"(?:(?:async\s+)?function\s+(?P<func>[A-Za-z_$][\w$]*)|"
    r"(?:abstract\s+)?class\s+(?P<cls>[A-Za-z_$][\w$]*)|"
    r"interface\s+(?P<iface>[A-Za-z_$][\w$]*)|"
    r"type\s+(?P<type>[A-Za-z_$][\w$]*)\s*=|"
    r"(?:const|let)\s+(?P<arrow>[A-Za-z_$][\w$]*)\s*=\s*(?:async\s*)?(?:\([^)]*\)|[A-Za-z_$][\w$]*)\s*(?::[^=]+)?=>)"
)


def has_tree_sitter() -> bool:
    """Return True when optional tree-sitter bindings are installed."""
    return (
        importlib.util.find_spec("tree_sitter") is not None
        and importlib.util.find_spec("tree_sitter_typescript") is not None
    )


def detect_language(path: Path) -> str | None:
    suffix = path.suffix.lower()
    if suffix in PY_EXTS:
        return "python"
    if suffix in TS_EXTS:
        return "typescript"
    if suffix in JS_EXTS:
        return "javascript"
    return None


def _make_symbol(
    *,
    rel_path: str,
    language: str,
    kind: str,
    name: str,
    start_line: int,
    end_line: int,
    lines: list[str],
    blob_sha: str,
    doc: str,
    parser: str,
) -> CodeSymbol:
    start = max(1, start_line)
    end = max(start, min(len(lines), end_line))
    snippet = "\n".join(lines[start - 1 : end])
    sig = lines[start - 1].strip()
    return CodeSymbol(
        id=f"{rel_path}:{name}:{start}",
        path=rel_path,
        language=language,
        kind=kind,
        name=name,
        start_line=start,
        end_line=end,
        blob_sha=blob_sha,
        snippet_sha=compute_snippet_sha(snippet),
        signature=sig[:180],
        doc=doc.strip(),
        source=snippet,
        parser=parser,
    )


def parse_python(rel_path: str, raw_bytes: bytes) -> list[CodeSymbol]:
    text = raw_bytes.decode("utf-8", errors="replace")
    lines = text.splitlines()
    blob_sha = compute_blob_sha(raw_bytes)
    try:
        tree = ast.parse(text, filename=rel_path)
    except SyntaxError:
        return []

    symbols: list[CodeSymbol] = []
    for node in tree.body:
        if isinstance(node, ast.ClassDef):
            end = getattr(node, "end_lineno", node.lineno) or node.lineno
            symbols.append(
                _make_symbol(
                    rel_path=rel_path,
                    language="python",
                    kind="class",
                    name=node.name,
                    start_line=node.lineno,
                    end_line=end,
                    lines=lines,
                    blob_sha=blob_sha,
                    doc=ast.get_docstring(node) or "",
                    parser="ast",
                )
            )
            for child in node.body:
                if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    c_end = getattr(child, "end_lineno", child.lineno) or child.lineno
                    symbols.append(
                        _make_symbol(
                            rel_path=rel_path,
                            language="python",
                            kind="method",
                            name=f"{node.name}.{child.name}",
                            start_line=child.lineno,
                            end_line=c_end,
                            lines=lines,
                            blob_sha=blob_sha,
                            doc=ast.get_docstring(child) or "",
                            parser="ast",
                        )
                    )
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            end = getattr(node, "end_lineno", node.lineno) or node.lineno
            symbols.append(
                _make_symbol(
                    rel_path=rel_path,
                    language="python",
                    kind="function",
                    name=node.name,
                    start_line=node.lineno,
                    end_line=end,
                    lines=lines,
                    blob_sha=blob_sha,
                    doc=ast.get_docstring(node) or "",
                    parser="ast",
                )
            )
    return symbols


def _extract_leading_jsdoc(lines: list[str], decl_index: int) -> str:
    collected: list[str] = []
    idx = decl_index - 1
    while idx >= 0:
        stripped = lines[idx].strip()
        if not stripped:
            if collected:
                break
            idx -= 1
            continue
        if stripped.startswith("//"):
            collected.append(stripped.lstrip("/ "))
            idx -= 1
            continue
        if stripped.endswith("*/"):
            while idx >= 0:
                part = lines[idx].strip()
                cleaned = part.strip("/* ").strip()
                if cleaned:
                    collected.append(cleaned)
                if "/*" in part:
                    break
                idx -= 1
            break
        break
    collected.reverse()
    return " ".join(collected)


def _find_block_end(lines: list[str], start_idx: int) -> int:
    depth = 0
    seen_open = False
    for idx in range(start_idx, len(lines)):
        line = lines[idx]
        for ch in line:
            if ch == "{":
                depth += 1
                seen_open = True
            elif ch == "}":
                depth -= 1
                if seen_open and depth <= 0:
                    return idx + 1
        if not seen_open and line.rstrip().endswith(";"):
            return idx + 1
    return min(len(lines), start_idx + 1)


def _parse_ts_with_scanner(rel_path: str, raw_bytes: bytes, language: str) -> list[CodeSymbol]:
    text = raw_bytes.decode("utf-8", errors="replace")
    lines = text.splitlines()
    blob_sha = compute_blob_sha(raw_bytes)
    symbols: list[CodeSymbol] = []

    for idx, line in enumerate(lines):
        match = _TS_DECL_RE.match(line)
        if not match:
            continue
        if match.group("func"):
            kind, name = "function", match.group("func")
        elif match.group("cls"):
            kind, name = "class", match.group("cls")
        elif match.group("iface"):
            kind, name = "interface", match.group("iface")
        elif match.group("type"):
            kind, name = "type", match.group("type")
        else:
            kind, name = "function", match.group("arrow")

        end_line = _find_block_end(lines, idx)
        doc = _extract_leading_jsdoc(lines, idx)
        symbols.append(
            _make_symbol(
                rel_path=rel_path,
                language=language,
                kind=kind,
                name=name,
                start_line=idx + 1,
                end_line=end_line,
                lines=lines,
                blob_sha=blob_sha,
                doc=doc,
                parser="ts-scanner",
            )
        )
    return symbols


def _parse_ts_with_tree_sitter(rel_path: str, raw_bytes: bytes, language: str) -> list[CodeSymbol]:
    """Optional tree-sitter AST extraction when tree-sitter bindings are installed."""
    import tree_sitter_typescript as tst  # type: ignore[import-not-found]
    from tree_sitter import Language, Parser  # type: ignore[import-not-found]

    lang_obj = Language(tst.language_tsx() if rel_path.endswith(".tsx") else tst.language_typescript())
    parser = Parser(lang_obj)
    tree = parser.parse(raw_bytes)
    text = raw_bytes.decode("utf-8", errors="replace")
    lines = text.splitlines()
    blob_sha = compute_blob_sha(raw_bytes)

    node_kind_map = {
        "function_declaration": "function",
        "class_declaration": "class",
        "method_definition": "method",
        "interface_declaration": "interface",
        "type_alias_declaration": "type",
    }
    symbols: list[CodeSymbol] = []

    def walk(node: object) -> None:
        node_type = getattr(node, "type", "")
        if node_type in node_kind_map:
            name_node = node.child_by_field_name("name")  # type: ignore[attr-defined]
            if name_node is not None:
                name = raw_bytes[name_node.start_byte : name_node.end_byte].decode("utf-8", errors="replace")
                start_line = node.start_point[0] + 1  # type: ignore[attr-defined]
                end_line = node.end_point[0] + 1  # type: ignore[attr-defined]
                doc = _extract_leading_jsdoc(lines, start_line - 1)
                symbols.append(
                    _make_symbol(
                        rel_path=rel_path,
                        language=language,
                        kind=node_kind_map[node_type],
                        name=name,
                        start_line=start_line,
                        end_line=end_line,
                        lines=lines,
                        blob_sha=blob_sha,
                        doc=doc,
                        parser="tree-sitter",
                    )
                )
        for child in getattr(node, "children", []):
            walk(child)

    walk(tree.root_node)
    return symbols


def parse_source_file(rel_path: str, raw_bytes: bytes, language: str) -> list[CodeSymbol]:
    if language == "python":
        return parse_python(rel_path, raw_bytes)
    if language in {"typescript", "javascript"} and has_tree_sitter():
        try:
            return _parse_ts_with_tree_sitter(rel_path, raw_bytes, language)
        except Exception:
            return _parse_ts_with_scanner(rel_path, raw_bytes, language)
    return _parse_ts_with_scanner(rel_path, raw_bytes, language)
