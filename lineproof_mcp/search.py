"""Search code sections with BM25 and character n-grams, and abstain when too little of the question is covered."""

from __future__ import annotations

import math
import re
from collections import Counter
from functools import lru_cache

from .types import CodeSymbol, RepoIndex
from .vocabulary import SIMILAR_TO, STOP, stem, words

NO_EVIDENCE = "Not enough evidence in repository."
DEFAULT_THRESHOLD = 0.35
WEIGHTS = {"name": 4, "path": 2, "doc": 2, "source": 1}
SIMILAR_WEIGHT = 0.5
RRF_K = 60
K1, B = 1.2, 0.75
TEST_PENALTY = 0.8  # tests repeat the words of the code they check, so the code itself should come first


def _ngrams(text: str, size: int = 4) -> list[str]:
    padded = f" {' '.join(words(text))} "
    return [padded[at:at + size] for at in range(max(1, len(padded) - size + 1))] if padded.strip() else []


@lru_cache(maxsize=50_000)
def _describe(path: str, name: str, doc: str, source: str) -> tuple[Counter[str], frozenset[str], Counter[str]]:
    """Count the words of one section. Kept between searches, so an edit only costs the sections it changed."""
    terms: Counter[str] = Counter()
    for text, weight in ((name, WEIGHTS["name"]), (path, WEIGHTS["path"]), (doc, WEIGHTS["doc"]), (source, WEIGHTS["source"])):
        for word in words(text):
            terms[stem(word)] += weight
    return terms, frozenset(stem(word) for word in words(name)), Counter(_ngrams(f"{name} {doc}"))


class HybridCodeSearch:
    def __init__(self, index: RepoIndex) -> None:
        self.index = index
        self._terms: list[Counter[str]] = []
        self._names: list[frozenset[str]] = []
        found_in: Counter[str] = Counter()
        grams = []
        for item in index.symbols:
            terms, names, pieces = _describe(item.path, item.name, item.doc, item.source)
            self._terms.append(terms)
            self._names.append(names)
            found_in.update(terms.keys())
            grams.append(pieces)

        total = len(index.symbols)
        self._lengths = [terms.total() for terms in self._terms]
        self._average = (sum(self._lengths) / total if total else 0) or 1
        self._idf = {term: math.log(1 + (total - count + 0.5) / (count + 0.5)) for term, count in found_in.items()}
        self._idf_missing = math.log(1 + (total + 0.5) / 0.5)
        gram_count = Counter(gram for counts in grams for gram in counts)
        self._gram_idf = {gram: math.log((1 + total) / (1 + count)) + 1 for gram, count in gram_count.items()}
        self._vectors = [self._vector(counts) for counts in grams]

    def _vector(self, counts: Counter[str]) -> dict[str, float]:
        vector = {gram: (1 + math.log(count)) * self._gram_idf[gram]
                  for gram, count in counts.items() if gram in self._gram_idf}
        size = math.sqrt(sum(value * value for value in vector.values()))
        return {gram: value / size for gram, value in vector.items()} if size else {}

    def _bm25(self, at: int, term: str) -> float:
        count = self._terms[at].get(term, 0)
        if not count:
            return 0.0
        score = count * (K1 + 1) / (count + K1 * (1 - B + B * self._lengths[at] / self._average))
        # The place that defines something beats places that mention it.
        return self._idf[term] * (score + (term in self._names[at]))

    def search(self, query: str, *, k: int = 5, threshold: float = DEFAULT_THRESHOLD) -> dict[str, object]:
        asked = list(dict.fromkeys(words(query)))
        asked = [word for word in asked if word not in STOP] or asked
        # Each question word is one idea. Matching any similar word covers it, at half weight.
        ideas = {stem(word): word for word in asked}
        importance = {
            term: max(self._idf.get(option, 0) for option in (term, *SIMILAR_TO.get(term, ()))) or self._idf_missing
            for term in ideas
        }
        reply: dict[str, object] = {"query": query, "commit_sha": self.index.commit_sha, "threshold": threshold}
        keyword: list[tuple[float, int]] = []
        fuzzy: list[tuple[float, int]] = []
        matches: dict[int, dict[str, float]] = {}
        vector = self._vector(Counter(_ngrams(" ".join(asked))))
        for at, terms in enumerate(self._terms):
            score = 0.0
            for term in ideas:
                best, kept = self._bm25(at, term), 1.0
                if not best:
                    best, kept = max((SIMILAR_WEIGHT * self._bm25(at, other) for other in SIMILAR_TO.get(term, ())),
                                     default=0.0), 0.8
                if best:
                    score += best
                    matches.setdefault(at, {})[term] = kept
            if score:
                keyword.append((score, at))
            alike = sum(value * self._vectors[at].get(gram, 0) for gram, value in vector.items())
            if alike > 0.05:
                fuzzy.append((alike, at))

        fused: Counter[int] = Counter()
        for ranking in (keyword, fuzzy):
            for rank, (_, at) in enumerate(sorted(ranking, key=lambda pair: (-pair[0], pair[1])), start=1):
                fused[at] += 1 / (RRF_K + rank)

        scored = []
        for at, score in fused.items():
            matched = matches.get(at, {})
            whole = sum(importance.values()) or 1
            coverage = sum(importance[term] * kept for term, kept in matched.items()) / whole
            named = sum(importance[term] for term in matched
                        if self._names[at] & {term, *SIMILAR_TO.get(term, ())}) / whole
            if "test" not in ideas and re.search(r"(^|[/_.])tests?([/_.]|$)", self.index.symbols[at].path):
                score *= TEST_PENALTY
            scored.append((score, at, 0.7 * coverage + 0.3 * named, sorted(ideas[term] for term in matched)))
        scored.sort(key=lambda row: (-row[0] * (0.5 + 0.5 * row[2]), row[1]))

        top = scored[0][2] if scored else 0.0
        good = [row for row in scored[:k] if row[2] >= threshold] if top >= threshold else []
        reply.update({
            "top_confidence": round(top, 4),
            "abstained": not good,
            "decision": "Grounded match found." if good else NO_EVIDENCE,
            "results": [self._citation(rank, *row) for rank, row in enumerate(good, start=1)],
        })
        return reply

    def _citation(self, rank: int, score: float, at: int, confidence: float, matched: list[str]) -> dict[str, object]:
        item: CodeSymbol = self.index.symbols[at]
        return {
            "rank": rank, "id": item.id, "path": item.path, "language": item.language, "kind": item.kind,
            "name": item.name, "start_line": item.start_line, "end_line": item.end_line, "line_range": item.line_range,
            "blob_sha": item.blob_sha, "snippet_sha": item.snippet_sha, "signature": item.signature,
            "confidence": round(confidence, 4), "matched_terms": matched, "permalink": item.permalink,
        }
