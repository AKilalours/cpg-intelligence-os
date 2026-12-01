"""Four ways to match a messy name or code back to a canonical record (docs/decisions.md 129): exact,
normalized, character n-gram, and embeddings. A method only ever auto-accepts when it is confident (a
top score over a threshold, clearly ahead of the runner-up); anything else goes to a person, the same
confidence-over-coverage bar `_resolve_invoice` already uses for a damaged invoice reference
(docs/decisions.md 125) -- a wrong guess here would misdirect real correspondence to the wrong
retailer or the wrong SKU, not just rank it low.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass

from cpgos.agent.retrieval import ngram_similarity
from cpgos.llm import embeddings

_LEGAL_SUFFIX_RE = re.compile(r"\b(inc|incorporated|llc|l l c|corp|corporation|co|company|ltd|limited)\.?\b")


def normalize_name(s: str) -> str:
    s = s.lower()
    s = re.sub(r"[^a-z0-9 ]", " ", s)
    s = _LEGAL_SUFFIX_RE.sub(" ", s)
    return re.sub(r"\s+", " ", s).strip()


def normalize_code(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", s.lower())


@dataclass
class Match:
    method: str
    matched: str | None       # the canonical candidate, or None when sent to a person
    confidence: float | None


def match_exact(query: str, candidates: list[str]) -> Match:
    return Match("exact", query, 1.0) if query in candidates else Match("exact", None, None)


def match_normalized(query: str, candidates: list[str], normalize=normalize_name) -> Match:
    nq = normalize(query)
    for c in candidates:
        if normalize(c) == nq:
            return Match("normalized", c, 1.0)
    return Match("normalized", None, None)


def _best(scores: list[float], candidates: list[str], threshold: float, margin: float) -> tuple[str | None, float | None]:
    if not scores:
        return None, None
    order = sorted(range(len(scores)), key=lambda i: -scores[i])
    top = scores[order[0]]
    second = scores[order[1]] if len(order) > 1 else 0.0
    if top >= threshold and (top - second) >= margin:
        return candidates[order[0]], top
    return None, None


def match_ngram(query: str, candidates: list[str], threshold: float = 0.5, margin: float = 0.15) -> Match:
    scores = [ngram_similarity(query, c) for c in candidates]
    m, conf = _best(scores, candidates, threshold, margin)
    return Match("ngram", m, conf)


def _cosine(a: list[float], b: list[float]) -> float:
    num = sum(x * y for x, y in zip(a, b))
    da = math.sqrt(sum(x * x for x in a))
    db = math.sqrt(sum(y * y for y in b))
    return num / (da * db) if da and db else 0.0


def match_embedding(query: str, candidates: list[str], candidate_vectors: list[list[float]] | None = None,
                    threshold: float = 0.8, margin: float = 0.03, mode: str | None = None) -> Match:
    qv = embeddings.embed_many([query], mode=mode)[0]
    vecs = candidate_vectors if candidate_vectors is not None else embeddings.embed_many(candidates, mode=mode)
    scores = [_cosine(qv, v) for v in vecs]
    m, conf = _best(scores, candidates, threshold, margin)
    return Match("embedding", m, conf)


METHODS = ("exact", "normalized", "ngram", "embedding")
