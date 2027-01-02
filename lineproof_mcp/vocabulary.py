"""Words for search: splitting identifiers, stemming, and Hinglish to English. Mirrors web/search.js."""

from __future__ import annotations

import re
from functools import lru_cache

STOP = frozenset((
    "a an and are as at be by can code do does file files find for from function get how i in is it me "
    "of on or project show that the this to used uses using what when where which who why with work works "
    "kya kaise kahan kyun kab kaun ye yeh wo woh hai hain ho hota hoti hote ka ki ke ko se mein me par aur ya "
    "karta karti karte karo kar karna kiya aata aati aate jata jati jate milta milti milte pata na nahi to theek kaam "
    "bata batao wala wali banta banti bante chalta chalti chalte hua hui gaya gayi its if we know isn t s there about happen happens come comes "
    "क्या कैसे कहाँ है हैं होता होती का की के को से में"
).split())

# Everyday words, English and Hinglish, that code usually spells differently.
SIMILAR = [group.split() for group in (
    "login signin auth authenticate password pahchan", "delete remove hatana mitana", "download fetch laana",
    "save store write persist rakhna bacha", "error exception fail galti गलती", "start run init main shuru chalana chalu",
    "show display render dikhana", "search find retrieve lookup dhoondhna khojna dhund khoj खोज",
    "check verify validate jaanch", "result verdict faisla nateeja फैसला", "test evaluate score parakhna hisaab",
    "load read padhna", "create make build banana", "settings config options", "stop close shutdown band",
    "send post dispatch bhejo", "extract parse nikalo", "timeout ttl delay samay", "handle catch recover sambhal",
    "security auth suraksha",
)]


@lru_cache(maxsize=100_000)
def stem(word: str) -> str:
    """Bring "evaluates", "evaluated" and "evaluate" together."""
    if len(word) < 5:
        return re.sub(r"(..)e$", r"\1", re.sub(r"([^s])s$", r"\1", word))
    if re.search(r"h(ta|ti|te|na|ne|ni)$", word):  # Hinglish verbs: dhoondhna, dhoondhta
        return word[:-2]
    word = re.sub(r"(ations?|ings?|ed|es|s)$", "", word)
    return re.sub(r"at$", "", re.sub(r"(at)?e$", "", word))


def words(text: str) -> list[str]:
    spaced = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", re.sub(r"([A-Z]+)([A-Z][a-z])", r"\1 \2", text))
    # \w alone splits Hindi words at their vowel signs.
    return re.findall(r"[^\W_\u0900-\u097f]+|[\u0900-\u097f]+", spaced.lower())


def _similar() -> dict[str, set[str]]:
    table: dict[str, set[str]] = {}
    for group in SIMILAR:
        for word in group:
            table.setdefault(stem(word), set()).update(stem(other) for other in group if other != word)
    return table


SIMILAR_TO = _similar()
