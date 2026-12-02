"""Expected deductions from the plan (docs/decisions.md 130), scored on many fresh simulated ledgers:
today's engine, unchanged, beside an independent forecast-based flag, both read against the hidden
truth. Same pattern as cpgos/finance/consistency_seeds.py.
"""

from __future__ import annotations

from decimal import Decimal

import psycopg

from cpgos.finance import cashapp, deductions, evidence
from cpgos.finance import expected as exp
from cpgos.finance.evaluate import rate
from cpgos.finance.world import WorldConfig, build_world
from cpgos.forecast import data as fdata
from cpgos.ingest.reference import load_deduction_codes

EXPECTED_SEEDS_VERSION = "expected-seeds-1.0.0"


def engine_action(verdict: str) -> str:
    return {"valid": "accept", "invalid": "dispute", "partially_valid": "dispute"}.get(verdict, "undecided")


def run_world(conn: psycopg.Connection, sales, w: fdata.Weekly, world_seed: int, evidence_seed: int) -> list[dict]:
    """Build a world, damage its evidence at the default rate, assess it with today's engine (unchanged),
    and compute the forecast-based flag alongside it; one row per in-scope scan-back claim."""
    load_deduction_codes(conn)
    build_world(conn, sales, WorldConfig(seed=world_seed), source_note=f"seed {world_seed}")
    evidence.degrade(conn, evidence.EvidenceConfig(seed=evidence_seed))
    cashapp.apply(conn, cashapp.match_all(conn, "full"))
    with conn.transaction():
        conn.execute("SET LOCAL ROLE cpgos_engine")
        assessed = deductions.assess_all(conn)
        expectations = exp.compute(conn, w, assessed)
    truth = {d: (v, Decimal(va), r) for d, v, va, r in
            conn.execute("SELECT deduction_id, is_valid, valid_amount, reason FROM eval.gt_deduction")}
    by_id = {a.deduction_id: a for a in assessed}
    out = []
    for e in expectations:
        if e.deduction_id not in truth:
            continue
        is_valid, valid_amount, reason = truth[e.deduction_id]
        out.append({
            "world_seed": world_seed, "claim": e.claim_number, "reason": reason, "is_valid": is_valid,
            "amount": str(e.amount), "invalid_dollars": str(e.amount - valid_amount),
            "engine_action": engine_action(by_id[e.deduction_id].verdict),
            "flagged": e.flagged,
            "expected_forecast": None if e.expected_forecast is None else str(e.expected_forecast),
            "expected_pos": None if e.expected_pos is None else str(e.expected_pos),
        })
    return out


def pool(rows: list[dict]) -> dict:
    """reason in ('overclaim', 'valid') only: the two ground-truth categories a forecast expectation
    can actually speak to (docs/decisions.md 130). 'Missed by the engine' means the engine's own verdict
    would not have stopped payment (accept or undecided, not dispute) -- the flag's value add is
    specifically whether it catches real dollars there, not whether it agrees with a dispute the engine
    already made."""
    scoped = [r for r in rows if r["reason"] in ("overclaim", "valid")]
    overclaim = [r for r in scoped if r["reason"] == "overclaim"]
    valid = [r for r in scoped if r["reason"] == "valid"]
    flagged = [r for r in scoped if r["flagged"]]
    true_positives = [r for r in flagged if r["reason"] == "overclaim"]
    missed_by_engine = [r for r in overclaim if r["engine_action"] != "dispute"]
    caught_before_payment = [r for r in missed_by_engine if r["flagged"]]
    still_missed = [r for r in missed_by_engine if not r["flagged"]]
    return {
        "claims_in_scope": len(scoped), "overclaim_claims": len(overclaim), "valid_claims": len(valid),
        "base_rate_of_inflated_claims": rate(len(overclaim), len(scoped)),
        "worlds": len({r["world_seed"] for r in rows}),
        "flag_precision": rate(len(true_positives), len(flagged)),
        "flag_recall": rate(len(true_positives), len(overclaim)),
        "valid_claims_wrongly_flagged": rate(sum(1 for r in valid if r["flagged"]), len(valid)),
        "engine_false_dispute_rate": rate(sum(1 for r in valid if r["engine_action"] == "dispute"), len(valid)),
        "engine_missed_overclaims": rate(len(missed_by_engine), len(overclaim)),
        "dollars_caught_before_payment": str(sum((Decimal(r["invalid_dollars"]) for r in caught_before_payment), Decimal(0))),
        "dollars_still_missed": str(sum((Decimal(r["invalid_dollars"]) for r in still_missed), Decimal(0))),
        "dollars_at_stake_engine_missed": str(sum((Decimal(r["invalid_dollars"]) for r in missed_by_engine), Decimal(0))),
    }


def pool_pos_descriptive(rows: list[dict], margin: Decimal) -> dict:
    """The same flag logic applied to expected_pos (the engine's own real-POS support) instead of
    expected_forecast, at the same margin -- descriptive only. docs/decisions.md 130's ship rule was
    written against the forecast-based flag alone ("expected_pos is not re-flagged since that is only
    the engine's own number restated"); this is not a second rule and does not affect ship/no-ship. Its
    only purpose is diagnostic: if the join and margin logic that are shared with the forecast flag
    produce sane numbers here, a bad forecast-flag result is not explained by a plumbing bug."""
    scoped = [r for r in rows if r["reason"] in ("overclaim", "valid") and r["expected_pos"] is not None]
    overclaim = [r for r in scoped if r["reason"] == "overclaim"]
    valid = [r for r in scoped if r["reason"] == "valid"]
    flagged = [r for r in scoped if Decimal(r["amount"]) > Decimal(r["expected_pos"]) * (1 + margin)]
    true_positives = [r for r in flagged if r["reason"] == "overclaim"]
    return {
        "claims_scored": len(scoped), "overclaim_claims": len(overclaim), "valid_claims": len(valid),
        "precision": rate(len(true_positives), len(flagged)),
        "recall": rate(len(true_positives), len(overclaim)),
        "valid_claims_wrongly_flagged": rate(sum(1 for r in valid if r in flagged), len(valid)),
    }
