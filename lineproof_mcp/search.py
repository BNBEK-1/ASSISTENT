"""Hybrid RRF code search (BM25 + char n-gram TF-IDF) with abstention."""

from __future__ import annotations

import math
from collections import Counter

from .git_utils import build_github_permalink
from .hinglish import char_ngrams, tokenize_code
from .types import CitationResult, CodeSymbol, RepoIndex


class HybridCodeSearch:
    """Searches indexed Python and TypeScript symbols using RRF."""

    def __init__(self, index: RepoIndex, *, k1: float = 1.4, b: float = 0.70, rrf_k: int = 60) -> None:
        self.index = index
        self.k1 = k1
        self.b = b
        self.rrf_k = rrf_k
        self._symbols = index.symbols

        self._tf: list[Counter[str]] = []
        self._len: list[int] = []
        self._name_tokens: list[set[str]] = []
        self._all_tokens: list[set[str]] = []
        df: Counter[str] = Counter()
        char_df: Counter[str] = Counter()
        raw_char_lists: list[list[str]] = []

        for sym in self._symbols:
            # Weight symbol names and paths higher than raw body text.
            boosted_text = f"{sym.name} {sym.name} {sym.path} {sym.doc} {sym.signature} {sym.source}"
            toks = tokenize_code(boosted_text)
            tf = Counter(toks)
            self._tf.append(tf)
            self._len.append(len(toks))
            self._name_tokens.append(set(tokenize_code(f"{sym.name} {sym.path}")))
            self._all_tokens.append(set(toks))
            for t in tf:
                df[t] += 1

            c_grams = char_ngrams(f"{sym.name} {sym.doc} {sym.signature}", n=4)
            raw_char_lists.append(c_grams)
            for g in set(c_grams):
                char_df[g] += 1

        n_docs = max(1, len(self._symbols))
        self._avg_len = (sum(self._len) / n_docs) or 1.0
        self._idf = {t: math.log(1.0 + (n_docs - f + 0.5) / (f + 0.5)) for t, f in df.items()}
        self._char_idf = {g: math.log((1.0 + n_docs) / (1.0 + f)) + 1.0 for g, f in char_df.items()}
        self._char_vecs = [self._tfidf_vec(grams) for grams in raw_char_lists]

    def _tfidf_vec(self, grams: list[str]) -> dict[str, float]:
        if not grams:
            return {}
        tf = Counter(grams)
        vec = {g: (1.0 + math.log(f)) * self._char_idf.get(g, 0.0) for g, f in tf.items() if g in self._char_idf}
        norm = sum(v * v for v in vec.values()) ** 0.5
        return {g: v / norm for g, v in vec.items()} if norm > 0.0 else {}

    @staticmethod
    def _dot(a: dict[str, float], b: dict[str, float]) -> float:
        if len(a) > len(b):
            a, b = b, a
        return sum(val * b[k] for k, val in a.items() if k in b)

    def search(self, query: str, *, k: int = 5, threshold: float = 0.35) -> dict[str, object]:
        if not self._symbols:
            return {
                "query": query,
                "commit_sha": self.index.commit_sha,
                "abstained": True,
                "decision": "Not enough evidence in repository.",
                "results": [],
            }

        q_tokens = tokenize_code(query, expand_hinglish=True)
        q_set = set(q_tokens)
        q_char = self._tfidf_vec(char_ngrams(query, n=4))
        if not q_tokens:
            return {
                "query": query,
                "commit_sha": self.index.commit_sha,
                "abstained": True,
                "decision": "Not enough evidence in repository.",
                "results": [],
            }

        bm25_scores: list[tuple[int, float]] = []
        vec_scores: list[tuple[int, float]] = []
        for idx in range(len(self._symbols)):
            tf = self._tf[idx]
            denom_base = self.k1 * (1.0 - self.b + self.b * (self._len[idx] / self._avg_len))
            bm25 = 0.0
            for t in q_tokens:
                freq = tf.get(t, 0)
                if freq:
                    bm25 += self._idf.get(t, 0.0) * (freq * (self.k1 + 1.0)) / (freq + denom_base)
            bm25_scores.append((idx, bm25))
            vec_scores.append((idx, self._dot(q_char, self._char_vecs[idx])))

        bm25_ranked = sorted(bm25_scores, key=lambda item: (-item[1], item[0]))
        vec_ranked = sorted(vec_scores, key=lambda item: (-item[1], item[0]))

        fused: dict[int, float] = {}
        for rank, (idx, score) in enumerate(bm25_ranked, start=1):
            if score > 0.0:
                fused[idx] = fused.get(idx, 0.0) + (1.0 / (self.rrf_k + rank))
        for rank, (idx, score) in enumerate(vec_ranked, start=1):
            if score > 0.0:
                fused[idx] = fused.get(idx, 0.0) + (1.0 / (self.rrf_k + rank))

        if not fused:
            return {
                "query": query,
                "commit_sha": self.index.commit_sha,
                "abstained": True,
                "decision": "Not enough evidence in repository.",
                "results": [],
            }

        ordered = sorted(fused.items(), key=lambda item: (-item[1], item[0]))
        max_rrf = ordered[0][1]

        results: list[CitationResult] = []
        for rank, (idx, rrf_score) in enumerate(ordered[:k], start=1):
            sym: CodeSymbol = self._symbols[idx]
            matched = sorted(q_set & self._all_tokens[idx])
            coverage = len(matched) / len(q_set)
            name_hit = len(q_set & self._name_tokens[idx]) / len(q_set)
            norm_rrf = rrf_score / max_rrf if max_rrf > 0 else 0.0
            confidence = max(0.0, min(1.0, (0.50 * coverage) + (0.30 * name_hit) + (0.20 * norm_rrf)))
            results.append(
                CitationResult(
                    symbol=sym,
                    rank=rank,
                    confidence=confidence,
                    raw_score=rrf_score,
                    term_coverage=coverage,
                    matched_terms=matched,
                    permalink=build_github_permalink(
                        self.index.remote_url,
                        self.index.commit_sha,
                        sym.path,
                        sym.start_line,
                        sym.end_line,
                    ),
                )
            )

        top_conf = results[0].confidence if results else 0.0
        abstained = (not results) or (top_conf < threshold)
        return {
            "query": query,
            "commit_sha": self.index.commit_sha,
            "threshold": threshold,
            "top_confidence": round(top_conf, 4),
            "abstained": abstained,
            "decision": "Not enough evidence in repository." if abstained else "Grounded match found.",
            "results": [] if abstained else [r.to_dict() for r in results],
        }
