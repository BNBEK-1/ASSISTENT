"""Find TypeScript and JavaScript declarations and where they end, without dependencies.

Strings, comments and regular expressions are blanked out first, so a brace inside one never counts as code.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

INSIDE_TEMPLATE = "\0"  # stands in for a line break that is text, not the end of a statement
REGEX_AFTER = set("(,=:[!&|?{;~^+-*%")
REGEX_WORDS = {"return", "typeof", "case", "in", "of", "delete", "void", "throw", "new", "else", "do", "yield", "await"}
NOT_METHODS = {"if", "for", "while", "switch", "catch", "return", "function", "new", "super", "await", "typeof"}

NAME = r"[A-Za-z_$][\w$]*"
DECLARATION = re.compile(
    r"(?:export\s+)?(?:default\s+)?(?:declare\s+)?(?:"
    rf"(?:async\s+)?function\b\s*\*?\s*(?P<function>{NAME})?"
    rf"|(?:abstract\s+)?class\b\s*(?P<class>(?!extends\b|implements\b){NAME})?"
    rf"|interface\s+(?P<interface>{NAME})"
    rf"|(?:const\s+)?enum\s+(?P<enum>{NAME})"
    rf"|type\s+(?P<type>{NAME})\s*(?=[<=])"
    rf"|(?:const|let|var)\s+(?P<variable>{NAME})(?P<annotation>\s*:[^=;]*?(?:=>[^=;]*?)*)?\s*="
    r"(?=\s*(?:async\b\s*)?(?:function\b|[<(]|[A-Za-z_$][\w$]*\s*=>))"
    r")"
)
MEMBER = re.compile(
    r"(?:(?:public|private|protected|static|async|override|readonly|abstract|get|set)\s+)*\*?\s*"
    rf"(?P<name>#?{NAME})\s*(?P<arrow>(?::[^=;]*?)?=\s*(?:async\s*)?(?=\(|{NAME}\s*=>))?"
)


@dataclass(frozen=True)
class Found:
    kind: str
    name: str
    start: int  # character offsets, end is exclusive
    end: int


INTERESTING = re.compile(r"[/'\"`{}]")
LITERALS = {
    "'": re.compile(r"'(?:\\(?:\r\n|[\s\S])|[^\\\r\n'])*'"),
    '"': re.compile(r'"(?:\\(?:\r\n|[\s\S])|[^\\\r\n"])*"'),
    "/": re.compile(r"/(?![*/])(?:\\.|\[(?:\\.|[^\]\\\r\n])*\]|[^/\\\[\r\n])+/"),
}
TEMPLATE_STOP = re.compile(r"\\[\s\S]|`|\$\{")
LINE_END = re.compile(r"[\r\n]|\Z")


def blank_literals(text: str) -> str:
    """Replace the inside of strings, comments and regular expressions with spaces. The length stays the same.

    Line breaks inside template literals become INSIDE_TEMPLATE.
    """
    out = list(text)
    size = len(text)

    def blank(start: int, end: int, line_break: str = "\n") -> None:
        for at in range(start, end):
            out[at] = "\r" if text[at] == "\r" else line_break if text[at] == "\n" else " "

    def regex_may_start(at: int) -> bool:
        """A slash divides after a value, and starts a regular expression everywhere else."""
        at -= 1
        while at >= 0 and out[at].isspace():
            at -= 1
        if at < 0 or out[at] in REGEX_AFTER or (out[at] == ">" and out[at - 1] == "="):
            return True
        end = at + 1
        while at >= 0 and (out[at].isalnum() or out[at] in "_$"):
            at -= 1
        return "".join(out[at + 1:end]) in REGEX_WORDS

    templates: list[int] = []  # brace depth at which each open `${` closes
    depth = at = 0
    while found := INTERESTING.search(text, at):
        at = found.start()
        char = text[at]
        if text.startswith("//", at):
            end = LINE_END.search(text, at).start()
            blank(at, end)
        elif text.startswith("/*", at):
            end = text.find("*/", at + 2) + 2
            end = end if end > 1 else size
            blank(at, end)
        elif char in LITERALS:
            # An unmatched quote is text in JSX, such as Don't.
            closed = LITERALS[char].match(text, at) if char != "/" or regex_may_start(at) else None
            end = closed.end() if closed else at + 1
            blank(at + 1, end - 1)
        elif char == "`" or (char == "}" and templates and templates[-1] == depth):
            if char == "}":
                templates.pop()
                depth -= 1
            end = size
            for stop in TEMPLATE_STOP.finditer(text, at + 1):
                if stop[0][0] != "\\":
                    end = stop.end()
                    if stop[0] == "${":
                        depth += 1
                        templates.append(depth)
                    break
            blank(at + 1, end - 1, INSIDE_TEMPLATE)
        else:
            depth += 1 if char == "{" else -1
            end = at + 1
        at = end
    return "".join(out)


def statement_end(code: str, start: int, *, needs_body: bool) -> int | None:
    """Return where the statement starting at start ends, or None when its brackets never close."""
    stack: list[str] = []
    pairs = {")": "(", "]": "[", "}": "{"}
    for at in range(start, len(code)):
        char = code[at]
        if char in "([{":
            stack.append(char)
        elif char in pairs:
            if not stack or stack.pop() != pairs[char]:
                return None if needs_body else at
            if char == "}" and not stack and needs_body:
                # `{ a: string } {` is a return type followed by the real body.
                if not re.match(r"(?:\[\])*(?:[ \t]*[{,]|\s*[|&>]|[ \t]*(?:is|extends|implements)\b)", code[at + 1:at + 40]):
                    return at + 1
        elif stack:
            continue
        elif char == ";":
            return at + 1
        elif char in "\r\n" and not needs_body and code[start:at].strip():
            before = code[start:at].rstrip()
            following = _after_space(code, at)
            after = code[following:following + 12]
            unfinished = before[-1] in "=(,+-*/%&|^?:<.!~" or before.endswith(("=>", " >>", " >>>"))
            continues = after[:1] in set("=.,?:+-*/%&|^<>)]}([`") or re.match(r"(?:as|satisfies|in|instanceof)\b", after)
            if not unfinished and not continues:
                return len(code[:at].rstrip())
    return None if stack or needs_body else len(code.rstrip())


def _skip(code: str, at: int, opening: str, closing: str) -> int:
    """Return the offset after the bracket group that starts at at, or at itself if there is none."""
    if code[at:at + 1] != opening:
        return at
    depth = 0
    for here in range(at, len(code)):
        if code[here] == opening:
            depth += 1
        elif code[here] == closing and not (closing == ">" and code[here - 1] == "="):
            depth -= 1
            if not depth:
                return here + 1
    return at


def _after_space(code: str, at: int) -> int:
    return re.compile(r"\s*").match(code, at).end()


def _is_function(code: str, at: int) -> bool:
    """Tell `= (a) => a` from a value in brackets such as `= (1 + 2)`."""
    at = re.compile(r"\s*(?:async\b\s*)?").match(code, at).end()
    at = _after_space(code, _skip(code, at, "<", ">"))
    if code[at:at + 1] != "(":
        return True
    return bool(re.compile(r"\s*(?:=>|:)").match(code, _skip(code, at, "(", ")")))


def _members(code: str, start: int, end: int, owner: str) -> list[Found]:
    found, at, depth = [], start, 0
    fresh = True  # at the start of a class member
    while at < end:
        char = code[at]
        if depth == 0 and fresh and (char.isalpha() or char in "_$#*"):
            match = MEMBER.match(code, at)
            called = match and code.startswith("(", _after_space(code, _skip(code, match.end(), "<", ">")))
            if match and match["name"] not in NOT_METHODS and (match["arrow"] or called):
                stop = statement_end(code, at, needs_body=not match["arrow"])
                if stop is not None and stop <= end:
                    found.append(Found("method", f"{owner}.{match['name']}", at, stop))
                    at = stop
                    continue
        if char in "([{":
            depth += 1
        elif char in ")]}":
            depth -= 1
        if char in ";}\n" and depth == 0:
            fresh = True
        elif not char.isspace():
            fresh = False
        at += 1
    return found


def find_declarations(code: str) -> list[Found]:
    """Find top-level declarations and class members in text prepared by blank_literals."""
    found: list[Found] = []
    at = depth = 0
    fresh = True  # at the start of a statement
    while at < len(code):
        char = code[at]
        if depth == 0 and fresh and char.isalpha():
            match = DECLARATION.match(code, at)
            kind = next((key for key in ("function", "class", "interface", "enum", "type", "variable")
                         if match and match[key]), "")
            if match and not kind:  # export default function () {} has no name
                kind = "function" if re.search(r"function\b", match[0]) else "class"
            if match:
                name = match[kind] or "default"
                stop = statement_end(code, at, needs_body=kind not in {"variable", "type"})
                if stop is not None:
                    if kind == "variable":
                        kind = "function" if _is_function(code, match.end()) else "constant"
                    found.append(Found(kind, name, at, stop))
                    if kind == "class":
                        body = code.find("{", match.end(), stop)
                        if body >= 0:
                            found.extend(_members(code, body + 1, stop - 1, name))
                    at = stop
                    continue
        if char in "([{":
            depth += 1
        elif char in ")]}":
            depth = max(0, depth - 1)
        if depth == 0 and char in ";}\r\n":
            fresh = True
        elif not char.isspace():
            fresh = False
        at += 1
    return found
