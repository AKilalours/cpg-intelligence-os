"""Score entity reconciliation: how well each of the four methods (cpgos/entities/match.py) resolves a
disclosed, deterministic variant (cpgos/entities/variants.py) of a retailer, distributor, or product
back to its one true canonical record. The rule, written first: docs/decisions.md 129.
"""

from __future__ import annotations

from cpgos.entities import match as m
from cpgos.entities.directory import CANONICAL
from cpgos.entities.variants import code_variant, name_variant
from cpgos.finance.evaluate import rate
from cpgos.llm import embeddings as emb

ENTITY_SCORE_VERSION = "entity-score-1.0.0"
N_PER_CANONICAL = 8          # variants per canonical retailer/distributor name
N_PER_PRODUCT = 3            # variants per canonical SKU code

DESIGN_SEED = 701
REPORT_SEED = 7001

# Chosen on development data (docs/decisions.md 129), before scoring the held-out variants.
THRESHOLDS = {
    "ngram": {"name": (0.5, 0.15), "code": (0.85, 0.1)},
    "embedding": {"name": (0.8, 0.03), "code": (0.85, 0.02)},
}
SIMPLICITY = ["exact", "normalized", "ngram", "embedding"]   # ties go to the earlier (simpler) one


def partner_candidates() -> list[str]:
    return CANONICAL["retailer"] + CANONICAL["distributor"]


def build_variants(seed: int, candidates: list[str], n_per: int, gen) -> list[tuple[str, str, str]]:
    """[(variant_text, true_canonical, op), ...], fully determined by (candidates, seed, n_per, gen)."""
    out = []
    for c in candidates:
        for i in range(n_per):
            v, op = gen(c, seed, i)
            out.append((v, c, op))
    return out


def score_method(method: str, variants: list[tuple[str, str, str]], candidates: list[str], kind: str,
                 mode: str | None = None) -> dict:
    normalize = m.normalize_name if kind == "name" else m.normalize_code
    n_th, n_mg = THRESHOLDS["ngram"][kind]
    e_th, e_mg = THRESHOLDS["embedding"][kind]
    vectors = emb.embed_many(candidates, mode=mode) if method == "embedding" else None
    correct = accepted = 0
    by_op: dict[str, dict] = {}
    wrong = []
    for text, truth, op in variants:
        if method == "exact":
            r = m.match_exact(text, candidates)
        elif method == "normalized":
            r = m.match_normalized(text, candidates, normalize=normalize)
        elif method == "ngram":
            r = m.match_ngram(text, candidates, threshold=n_th, margin=n_mg)
        elif method == "embedding":
            r = m.match_embedding(text, candidates, candidate_vectors=vectors, threshold=e_th, margin=e_mg, mode=mode)
        else:
            raise ValueError(f"unknown method {method!r}")
        slot = by_op.setdefault(op, {"n": 0, "accepted": 0, "correct": 0})
        slot["n"] += 1
        if r.matched is not None:
            accepted += 1
            slot["accepted"] += 1
            if r.matched == truth:
                correct += 1
                slot["correct"] += 1
            else:
                wrong.append({"text": text, "op": op, "truth": truth, "matched": r.matched, "confidence": r.confidence})
    return {
        "method": method, "n": len(variants),
        "precision": rate(correct, accepted),
        "recall": rate(correct, len(variants)),
        "review_rate": rate(len(variants) - accepted, len(variants)),
        "by_op": {op: {"n": v["n"], "accepted": v["accepted"], "correct": v["correct"]} for op, v in sorted(by_op.items())},
        "wrong": wrong[:25],
    }


def score_all(variants: list[tuple[str, str, str]], candidates: list[str], kind: str, mode: str | None = None) -> dict:
    return {meth: score_method(meth, variants, candidates, kind, mode=mode) for meth in m.METHODS}


def example_matches(method: str, variants: list[tuple[str, str, str]], candidates: list[str], kind: str,
                    mode: str | None = None, limit: int = 16, n_per: int = N_PER_CANONICAL) -> list[dict]:
    """A sample of real variant -> match pairs, for the "matched to" chip (web/app/evaluation). One
    variant per canonical record (not n_per in a row from the same one or two), so the sample is not
    just Walmart and Target repeated."""
    normalize = m.normalize_name if kind == "name" else m.normalize_code
    n_th, n_mg = THRESHOLDS["ngram"][kind]
    e_th, e_mg = THRESHOLDS["embedding"][kind]
    vectors = emb.embed_many(candidates, mode=mode) if method == "embedding" else None
    sample = variants[0::n_per][:limit]
    out = []
    for text, truth, op in sample:
        if method == "exact":
            r = m.match_exact(text, candidates)
        elif method == "normalized":
            r = m.match_normalized(text, candidates, normalize=normalize)
        elif method == "ngram":
            r = m.match_ngram(text, candidates, threshold=n_th, margin=n_mg)
        else:
            r = m.match_embedding(text, candidates, candidate_vectors=vectors, threshold=e_th, margin=e_mg, mode=mode)
        out.append({"text": text, "op": op, "truth": truth, "matched": r.matched, "confidence": r.confidence,
                   "correct": r.matched == truth if r.matched is not None else None})
    return out
