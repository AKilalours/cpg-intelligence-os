"""Today's engine against the engine with the invoice-consistency check (docs/decisions.md 126), on
many fresh worlds, compared claim by claim. Same pattern as cpgos/agent/seeds.py: every claim is new
to both engines, results are pooled, and the two are compared on the same claims with an exact
McNemar test: of the claims where exactly one was wrong, how often was it today's engine?
"""

from __future__ import annotations

import psycopg

from cpgos.agent.seeds import mcnemar_exact
from cpgos.finance import cashapp, deductions, evidence
from cpgos.finance.evaluate import rate
from cpgos.finance.world import WorldConfig, build_world
from cpgos.ingest.reference import load_deduction_codes

CONSISTENCY_SEEDS_VERSION = "consistency-seeds-1.0.0"


def engine_action(verdict: str) -> str:
    return {"valid": "accept", "invalid": "dispute", "partially_valid": "dispute"}.get(verdict, "undecided")


def run_world(conn: psycopg.Connection, sales, world_seed: int, evidence_seed: int) -> list[dict]:
    """Build a world, damage its evidence (the reference damage added in 125 included, at its default
    rate), assess it with and without the consistency check; one row per claim."""
    load_deduction_codes(conn)
    build_world(conn, sales, WorldConfig(seed=world_seed), source_note=f"seed {world_seed}")
    evidence.degrade(conn, evidence.EvidenceConfig(seed=evidence_seed))
    cashapp.apply(conn, cashapp.match_all(conn, "full"))
    with conn.transaction():
        conn.execute("SET LOCAL ROLE cpgos_engine")
        old = deductions.assess_all(conn, consistency_check=False)
        new = deductions.assess_all(conn, consistency_check=True)
    truth = {d: (v, r) for d, v, r in conn.execute("SELECT deduction_id, is_valid, reason FROM eval.gt_deduction")}
    region = {sid: code[:2] for sid, code in conn.execute("SELECT store_id, external_code FROM store")}
    store = dict(conn.execute("SELECT deduction_id, store_id FROM deduction"))
    new_by_id = {a.deduction_id: a for a in new}
    return [{"world_seed": world_seed, "evidence_seed": evidence_seed, "claim": a.claim_number,
             "region": region.get(store.get(a.deduction_id)), "truth_valid": truth[a.deduction_id][0],
             "truth_reason": truth[a.deduction_id][1], "old": engine_action(a.verdict), "old_rule": a.rule,
             "new": engine_action(new_by_id[a.deduction_id].verdict), "new_rule": new_by_id[a.deduction_id].rule}
            for a in old if a.deduction_id in truth]


def pool(rows: list[dict], regions: tuple[str, ...] | None = None) -> dict:
    r = [x for x in rows if regions is None or x["region"] in regions]

    def fd(who):   # disputed a valid claim
        return [x for x in r if x[who] == "dispute"], [x for x in r if x[who] == "dispute" and x["truth_valid"]]

    def fa(who):   # accepted an invalid claim
        return [x for x in r if x[who] == "accept"], [x for x in r if x[who] == "accept" and not x["truth_valid"]]

    out = {"claims": len(r), "worlds": len({x["world_seed"] for x in r})}
    for who in ("old", "new"):
        dn, dk = fd(who)
        an, ak = fa(who)
        out[who] = {"false_disputes": rate(len(dk), len(dn)), "false_approvals": rate(len(ak), len(an)),
                    "requests": sum(x[who] == "undecided" for x in r)}
    # Paired, on the same claims: wrong for only one of the two.
    o_fd = {(x["world_seed"], x["claim"]) for x in r if x["old"] == "dispute" and x["truth_valid"]}
    n_fd = {(x["world_seed"], x["claim"]) for x in r if x["new"] == "dispute" and x["truth_valid"]}
    o_fa = {(x["world_seed"], x["claim"]) for x in r if x["old"] == "accept" and not x["truth_valid"]}
    n_fa = {(x["world_seed"], x["claim"]) for x in r if x["new"] == "accept" and not x["truth_valid"]}
    out["paired"] = {
        "false_disputes": {"old_only": len(o_fd - n_fd), "new_only": len(n_fd - o_fd), "both": len(o_fd & n_fd),
                           "p_value": round(mcnemar_exact(len(o_fd - n_fd), len(n_fd - o_fd)), 6)},
        "false_approvals": {"old_only": len(o_fa - n_fa), "new_only": len(n_fa - o_fa), "both": len(o_fa & n_fa),
                            "p_value": round(mcnemar_exact(len(o_fa - n_fa), len(n_fa - o_fa)), 6)},
    }
    # What today's engine's false disputes became under the check, and whether it ever invents a new one.
    out["old_false_disputes_became"] = {a: sum(1 for x in r if x["old"] == "dispute" and x["truth_valid"] and x["new"] == a)
                                        for a in ("dispute", "undecided", "accept")}
    out["new_false_disputes_that_were_not_old"] = sum(
        1 for x in r if x["new"] == "dispute" and x["truth_valid"] and x["old"] != "dispute")
    return out
