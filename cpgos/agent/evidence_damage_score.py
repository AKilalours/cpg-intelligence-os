"""Score evidence retrieval on claims whose own reference or store is damaged, where decision 124 found
nothing to test: `raw_invoice_ref` was never damaged, so BM25's near-100% hit rate there never faced a
typo. The rule (which claims, which methods, which metrics) is written in docs/decisions.md 125, before
any of this is run; read with a privileged connection, like cpgos/agent/score.py, never as cpgos_agent.
"""

from __future__ import annotations

from collections import defaultdict

import psycopg

from cpgos.agent import investigate as inv
from cpgos.agent.evidence_gold import gold_records
from cpgos.agent.evidence_score import _claims, _region_of, build_retriever
from cpgos.agent.retrieval import Retriever, claim_query
from cpgos.agent.score import score as score_agent
from cpgos.agent.tools import Tools
from cpgos.finance.deductions import _kind
from cpgos.finance.evaluate import DESIGN_REGIONS, REPORT_REGIONS, rate

DAMAGE_SCORE_VERSION = "evidence-damage-score-1.0.0"
CONFIGS = {
    "bm25": {"use_embeddings": False, "alpha": 1.0},
    "bm25_fuzzy": {"use_embeddings": False, "fuzzy_ref": True, "beta": 0.5},
    "hybrid": {"use_embeddings": True, "alpha": 0.5},
}


def damaged_claim_ids(conn: psycopg.Connection) -> dict[int, str]:
    """Every claim this test is about, mapped to which damage it has: a scan-back with no store (the
    production overlay, p_claim_store_missing, unchanged) or a shortage/late-fee claim with a damaged
    reference (the held-out set added for this, cpgos/finance/evidence.py 2.1)."""
    out: dict[int, str] = {}
    for (did,) in conn.execute(
            """SELECT d.deduction_id FROM observed.deduction d JOIN deduction_code c ON c.deduction_code_id = d.deduction_code_id
               WHERE c.code = 'WP' AND d.store_id IS NULL"""):
        out[did] = "store"
    for (did,) in conn.execute("SELECT deduction_id FROM evidence.claim_ref_damage"):
        out[did] = "reference"
    return out


def _exact_join_candidates(conn: psycopg.Connection, c: dict, k: str) -> list[tuple]:
    """What today's deterministic tools alone find for this claim, with no retriever: at most one
    invoice, or the promotions at the one store they can resolve to, never a ranked five."""
    if k == "scan_back":
        with conn.transaction():
            conn.execute("SET LOCAL ROLE cpgos_agent")
            stores, promos, _, _ = inv.candidate_stores(Tools(conn), c, retriever=None)
        return [("promotion", p["promotion_id"]) for p in promos] if len(stores) == 1 else []
    row = conn.execute("SELECT invoice_id FROM invoice WHERE partner_id = %s AND upper(invoice_number) = upper(%s)",
                       (c["partner_id"], c.get("raw_invoice_ref") or "")).fetchone()
    return [("invoice", row[0])] if row else []


def _found_keys(conn: psycopg.Connection, retriever: Retriever | None, c: dict, k: str) -> list[tuple]:
    """Ranked keys found, best first. `retriever=None` means today's exact join, not a ranked search."""
    if retriever is None:
        return _exact_join_candidates(conn, c, k)
    kinds = {"promotion"} if k == "scan_back" else {"invoice"}
    hits = retriever.search(claim_query(c), top_k=len(retriever.cards), kinds=kinds, query_ref=c.get("raw_invoice_ref"))
    return [h.card.key for h in hits]


def _hit_block(ids: list[int], gold: dict, claims: dict, conn: psycopg.Connection, retriever: Retriever | None) -> dict:
    scoped = [d for d in ids if gold[d]["category"] in ("promotion", "invoice")]
    hits = 0
    recall_sum = 0.0
    ranks: list[int] = []
    for d in scoped:
        c = claims[d]
        k = _kind(c["code"], c["raw_reason"])
        order = _found_keys(conn, retriever, c, k)
        top5 = set(order[:5])
        gkeys = gold[d]["keys"]
        hits += int(gkeys.issubset(top5))
        recall_sum += len(gkeys & top5) / len(gkeys)
        rank = next((i + 1 for i, key in enumerate(order) if key in gkeys), None)
        if rank is not None:
            ranks.append(rank)
    n = len(scoped)
    return {"claims_with_a_decisive_record": n, "top5_hit_rate": rate(hits, n),
           "recall_at_5": round(recall_sum / n, 4) if n else None,
           "mean_rank_of_first_gold_record": round(sum(ranks) / len(ranks), 2) if ranks else None,
           "no_decisive_record": sum(1 for d in ids if gold[d]["category"] == "no_record")}


def score_retrieval(conn: psycopg.Connection, retriever: Retriever | None, damaged_ids: dict[int, str]) -> dict:
    """Top-5 hit rate etc. on the damaged claims only, split by what is damaged, overall, and by region."""
    ids = list(damaged_ids)
    gold = gold_records(conn, ids)
    claims = _claims(conn, ids)
    region_of = _region_of(conn)
    by_region: dict[str | None, list[int]] = defaultdict(list)
    for d in ids:
        by_region[region_of.get(d)].append(d)

    def block(scope: list[int]) -> dict:
        store_ids = [d for d in scope if damaged_ids.get(d) == "store"]
        ref_ids = [d for d in scope if damaged_ids.get(d) == "reference"]
        return {"store_damaged": _hit_block(store_ids, gold, claims, conn, retriever),
               "reference_damaged": _hit_block(ref_ids, gold, claims, conn, retriever)}

    out = {"all": block(ids)}
    for name, regs in (("design_region", DESIGN_REGIONS), ("report_region", REPORT_REGIONS)):
        scope = [d for r in regs for d in by_region.get(r, [])]
        out[name] = {"regions": list(regs), **block(scope)}
    return out


def compare_decisions(conn: psycopg.Connection, retriever: Retriever | None, deduction_ids: list[int]) -> dict:
    """Today's agent (retriever=None) or a retrieval-informed one, scored on the damaged claims only."""
    findings = inv.investigate(conn, deduction_ids, retriever=retriever)
    return score_agent(conn, findings)
