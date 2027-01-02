"""Identifier-aware tokenization and lightweight Hinglish-to-English query expansion."""

from __future__ import annotations

import re

CAMEL_SPLIT_RE = re.compile(r"([a-z0-9])([A-Z])")
TOKEN_RE = re.compile(r"[a-z0-9]+")

STOPWORDS: frozenset[str] = frozenset(
    {
        "a", "an", "and", "are", "as", "at", "be", "by", "can", "do", "does",
        "for", "from", "how", "in", "is", "it", "of", "on", "or", "that", "the",
        "this", "to", "what", "when", "where", "which", "why", "with",
        # Common Hinglish glue words
        "hai", "hain", "ho", "hota", "hoti", "ka", "ke", "ki", "ko", "kya",
        "kaise", "kaha", "kahan", "karta", "karti", "karna", "kar", "karo",
        "mein", "me", "se", "aur", "ya", "ye", "yeh", "wo", "woh", "bata",
        "batao", "dikha", "dikhao", "wala", "wali", "par",
    }
)

HINGLISH_MAP: dict[str, list[str]] = {
    "chalu": ["start", "init", "run"],
    "band": ["stop", "close", "shutdown"],
    "dhund": ["search", "find", "lookup"],
    "dhundo": ["search", "find", "lookup"],
    "khoj": ["search", "query"],
    "galti": ["error", "exception", "fail"],
    "check": ["validate", "verify", "check"],
    "bacha": ["save", "store", "persist"],
    "bhejo": ["send", "post", "dispatch"],
    "nikalo": ["extract", "get", "parse"],
    "suraksha": ["auth", "security", "verify"],
    "pahchan": ["auth", "login", "token"],
    "samay": ["timeout", "ttl", "delay"],
    "hisaab": ["score", "compute", "calculate"],
    "sambhal": ["handle", "catch", "recover"],
}


def tokenize_code(text: str, *, expand_hinglish: bool = False) -> list[str]:
    """Split camelCase/snake_case identifiers into searchable lowercase terms."""
    spaced = CAMEL_SPLIT_RE.sub(r"\1 \2", text).replace("_", " ")
    raw = TOKEN_RE.findall(spaced.lower())
    out: list[str] = []
    for tok in raw:
        if expand_hinglish and tok in HINGLISH_MAP:
            out.extend(HINGLISH_MAP[tok])
            continue
        if tok in STOPWORDS or len(tok) < 2:
            continue
        out.append(tok)
    return out


def char_ngrams(text: str, n: int = 4) -> list[str]:
    cleaned = " ".join(tokenize_code(text, expand_hinglish=True))
    if not cleaned:
        return []
    padded = f" {cleaned} "
    if len(padded) < n:
        return [padded]
    return [padded[i : i + n] for i in range(len(padded) - n + 1)]
