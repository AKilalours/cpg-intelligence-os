"""Score evidence retrieval against the true decisive record, and a retrieval-informed agent against
today's agent, on the same claims. The rule is written first, in docs/decisions.md (123); read with a
privileged connection, like cpgos/agent/score.py, never as cpgos_agent.
"""

from __future__ import annotations

from collections import defaultdict

import psycopg

from cpgos.agent import investigate as inv
from cpgos.agent.evidence_gold import gold_records
from cpgos.agent.retrieval import Retriever, build_corpus, claim_query
from cpgos.agent.score import score as score_agent
from cpgos.agent.tools import Tools
from cpgos.finance.deductions import _kind
from cpgos.finance.evaluate import DESIGN_REGIONS, REPORT_REGIONS, rate

EVIDENCE_SCORE_VERSION = "evidence-score-1.0.0"
CONFIGS = {"bm25_only": {"use_embeddings": False, "alpha": 1.0},
          "embedding_only": {"use_embeddings": True, "alpha": 0.0},
          "hybrid": {"use_embeddings": True, "alpha": 0.5}}


def build_retriever(conn: psycopg.Connection, partner_id: int, use_embeddings: bool = True, alpha: float = 0.5,
                    mode: str | None = None, fuzzy_ref: bool = False, beta: float = 0.5) -> Retriever:
    return Retriever(build_corpus(conn, partner_id), use_embeddings=use_embeddings, alpha=alpha, mode=mode,
                     fuzzy_ref=fuzzy_ref, beta=beta)


def _claims(conn: psycopg.Connection, ids: list[int]) -> dict[int, dict]:
    out = {}
    with conn.transaction():
        conn.execute("SET LOCAL ROLE cpgos_agent")
        t = Tools(conn)
        for did in ids:
            out[did] = t.claim(did)
    return out


def _region_of(conn: psycopg.Connection) -> dict[int, str | None]:
    store = dict(conn.execute("SELECT deduction_id, store_id FROM deduction"))
    region = {sid: code[:2] for sid, code in conn.execute("SELECT store_id, external_code FROM store")}
    return {did: region.get(sid) for did, sid in store.items()}


def _hit_block(ids: list[int], gold: dict, claims: dict, retriever: Retriever) -> dict:
    """Only over claims with a decisive record on file (promotion or invoice); no-agreement and
    out-of-scope (spoils) claims are counted, not scored, per docs/decisions.md 123."""
    scoped = [d for d in ids if gold[d]["category"] in ("promotion", "invoice")]
    hits = 0
    recall_sum = 0.0
    ranks: list[int] = []
    for d in scoped:
        # The kind to search comes from the claim's own code and reason text (_kind), never from the
        # gold category: using the answer key to decide where to look, even though it happens to agree
        # with the claim's own type today, is a methodology smell a reviewer should be able to rule out
        # by reading this line, not by checking that it's redundant (docs/decisions.md 125).
        k = _kind(claims[d]["code"], claims[d]["raw_reason"])
        kinds = {"promotion"} if k == "scan_back" else {"invoice"}
        order = [h.card.key for h in retriever.search(claim_query(claims[d]), top_k=len(retriever.cards), kinds=kinds)]
        top5 = set(order[:5])
        gkeys = gold[d]["keys"]
        hits += int(gkeys.issubset(top5))
        recall_sum += len(gkeys & top5) / len(gkeys)
        rank = next((i + 1 for i, k in enumerate(order) if k in gkeys), None)
        if rank is not None:
            ranks.append(rank)
    n = len(scoped)
    return {"claims_with_a_decisive_record": n, "top5_hit_rate": rate(hits, n),
           "recall_at_5": round(recall_sum / n, 4) if n else None,
           "mean_rank_of_first_gold_record": round(sum(ranks) / len(ranks), 2) if ranks else None,
           "no_decisive_record": sum(1 for d in ids if gold[d]["category"] == "no_record"),
           "out_of_scope": sum(1 for d in ids if gold[d]["category"] == "out_of_scope")}


def score_retrieval(conn: psycopg.Connection, retriever: Retriever, deduction_ids: list[int]) -> dict:
    """Top-5 hit rate, recall@5, and mean rank of the true decisive record, overall and by region."""
    gold = gold_records(conn, deduction_ids)
    claims = _claims(conn, deduction_ids)
    region_of = _region_of(conn)
    by_region: dict[str | None, list[int]] = defaultdict(list)
    for d in deduction_ids:
        by_region[region_of.get(d)].append(d)
    out = {"all": _hit_block(deduction_ids, gold, claims, retriever)}
    for name, regs in (("design_region", DESIGN_REGIONS), ("report_region", REPORT_REGIONS)):
        ids = [d for r in regs for d in by_region.get(r, [])]
        out[name] = {"regions": list(regs), **_hit_block(ids, gold, claims, retriever)}
    return out


def compare_decisions(conn: psycopg.Connection, retriever: Retriever, deduction_ids: list[int] | None = None) -> dict:
    """Today's agent vs the same agent with its two exact-join heuristics swapped for a search over the
    evidence corpus, on the same claims. A measurement, not a ship gate (docs/decisions.md 123): PR 2 is
    where a change to the agent's decisions ships only if it is at least as accurate."""
    today = inv.investigate(conn, deduction_ids)
    retrieved = inv.investigate(conn, deduction_ids, retriever=retriever)
    return {"today": score_agent(conn, today), "retrieval_informed": score_agent(conn, retrieved)}
