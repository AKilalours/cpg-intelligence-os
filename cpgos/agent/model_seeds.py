"""Today's fixed playbook against the model-chosen tool loop (docs/decisions.md 127), on fresh worlds,
compared claim by claim. Same pattern as cpgos/agent/seeds.py and cpgos/finance/consistency_seeds.py:
every claim is new to both, pooled, and compared with an exact McNemar test.
"""

from __future__ import annotations

import psycopg

from cpgos.agent import investigate as inv
from cpgos.agent.model_agent import investigate_with_model
from cpgos.agent.retrieval import Retriever, build_corpus
from cpgos.agent.seeds import mcnemar_exact
from cpgos.finance import cashapp, deductions, evidence
from cpgos.finance.evaluate import rate
from cpgos.finance.world import WorldConfig, build_world
from cpgos.ingest.reference import load_deduction_codes
from cpgos.llm.base import Provider

MODEL_SEEDS_VERSION = "model-seeds-1.0.0"


def run_world(conn: psycopg.Connection, sales, world_seed: int, evidence_seed: int, provider: Provider) -> list[dict]:
    """Build a world, damage its evidence, run the engine, then today's playbook (no retriever, the
    live default) and the model loop (with a retriever: retrieval is one of its own tools); one row
    per claim the engine did not already find valid -- there is no choice to make on those either way."""
    load_deduction_codes(conn)
    build_world(conn, sales, WorldConfig(seed=world_seed), source_note=f"seed {world_seed}")
    evidence.degrade(conn, evidence.EvidenceConfig(seed=evidence_seed))
    cashapp.apply(conn, cashapp.match_all(conn, "full"))
    with conn.transaction():
        conn.execute("SET LOCAL ROLE cpgos_engine")
        assessed = deductions.assess_all(conn)
    deductions.save(conn, assessed)
    ids = [a.deduction_id for a in assessed if a.verdict != "valid"]
    partner = conn.execute("SELECT partner_id FROM trading_partner WHERE partner_type = 'distributor'").fetchone()[0]
    retriever = Retriever(build_corpus(conn, partner), use_embeddings=False, fuzzy_ref=True, beta=0.5)
    today = {f.deduction_id: f for f in inv.investigate(conn, ids, retriever=None)}
    model = {f.deduction_id: f for f in investigate_with_model(conn, provider, retriever, ids)}
    truth = {d: (v, r) for d, v, r in conn.execute("SELECT deduction_id, is_valid, reason FROM eval.gt_deduction")}
    region = {sid: code[:2] for sid, code in conn.execute("SELECT store_id, external_code FROM store")}
    store = dict(conn.execute("SELECT deduction_id, store_id FROM deduction"))
    return [{"world_seed": world_seed, "evidence_seed": evidence_seed, "claim": today[did].claim_number,
             "region": region.get(store.get(did)), "truth_valid": truth[did][0], "truth_reason": truth[did][1],
             "today": today[did].action, "today_rule": today[did].engine_rule, "model": model[did].action,
             "tool_calls": len(model[did].tool_calls)}
            for did in ids if did in truth]


def pool(rows: list[dict], regions: tuple[str, ...] | None = None) -> dict:
    r = [x for x in rows if regions is None or x["region"] in regions]

    def fd(who):   # disputed a valid claim
        return [x for x in r if x[who] == "dispute"], [x for x in r if x[who] == "dispute" and x["truth_valid"]]

    def fa(who):   # accepted an invalid claim
        return [x for x in r if x[who] == "accept"], [x for x in r if x[who] == "accept" and not x["truth_valid"]]

    out = {"claims": len(r), "worlds": len({x["world_seed"] for x in r})}
    for who in ("today", "model"):
        dn, dk = fd(who)
        an, ak = fa(who)
        out[who] = {"false_disputes": rate(len(dk), len(dn)), "false_approvals": rate(len(ak), len(an)),
                    "requests": sum(x[who] == "request" for x in r)}
    out["model_tool_calls"] = {"total": sum(x["tool_calls"] for x in r),
                               "mean_per_claim": round(sum(x["tool_calls"] for x in r) / len(r), 2) if r else None}
    t_fd = {(x["world_seed"], x["claim"]) for x in r if x["today"] == "dispute" and x["truth_valid"]}
    m_fd = {(x["world_seed"], x["claim"]) for x in r if x["model"] == "dispute" and x["truth_valid"]}
    t_fa = {(x["world_seed"], x["claim"]) for x in r if x["today"] == "accept" and not x["truth_valid"]}
    m_fa = {(x["world_seed"], x["claim"]) for x in r if x["model"] == "accept" and not x["truth_valid"]}
    out["paired"] = {
        "false_disputes": {"today_only": len(t_fd - m_fd), "model_only": len(m_fd - t_fd), "both": len(t_fd & m_fd),
                           "p_value": round(mcnemar_exact(len(t_fd - m_fd), len(m_fd - t_fd)), 6)},
        "false_approvals": {"today_only": len(t_fa - m_fa), "model_only": len(m_fa - t_fa), "both": len(t_fa & m_fa),
                            "p_value": round(mcnemar_exact(len(t_fa - m_fa), len(m_fa - t_fa)), 6)},
    }
    out["today_false_disputes_became"] = {a: sum(1 for x in r if x["today"] == "dispute" and x["truth_valid"] and x["model"] == a)
                                          for a in ("dispute", "request", "accept")}
    return out
