"""Many fresh worlds, claim by claim: today's engine against the engine with the invoice-consistency
check (docs/decisions.md 126), the pooled comparison, and the exact paired test."""

from __future__ import annotations

import pytest

from cpgos.finance import consistency_seeds as cs
from tests.test_finance_world import sales_fixture


def test_pooling_counts_each_claim_once_and_pairs_on_the_same_claim():
    row = lambda w, c, valid, old, new, reg="TX": {"world_seed": w, "claim": c, "region": reg, "truth_valid": valid,
                                                    "truth_reason": "x", "old": old, "old_rule": "r", "new": new}
    rows = [row(1, "A", True, "dispute", "undecided"), row(2, "A", True, "dispute", "undecided"),  # same id, two worlds
            row(1, "B", False, "dispute", "dispute"), row(1, "C", True, "accept", "accept"),
            row(1, "D", False, "dispute", "undecided"), row(1, "E", True, "dispute", "dispute", "CA")]
    p = cs.pool(rows)
    assert p["claims"] == 6 and p["worlds"] == 2
    assert p["paired"]["false_disputes"] == {"old_only": 2, "new_only": 0, "both": 1, "p_value": 0.5}
    assert p["old_false_disputes_became"] == {"dispute": 1, "undecided": 2, "accept": 0}
    assert p["new_false_disputes_that_were_not_old"] == 0
    assert cs.pool(rows, ("TX",))["claims"] == 5


def test_a_new_false_dispute_the_check_introduces_is_counted():
    row = lambda c, valid, old, new: {"world_seed": 1, "claim": c, "region": "TX", "truth_valid": valid,
                                      "truth_reason": "x", "old": old, "old_rule": "r", "new": new}
    rows = [row("A", True, "undecided", "dispute")]        # the check made a dispute that wasn't there before
    p = cs.pool(rows)
    assert p["new_false_disputes_that_were_not_old"] == 1
    assert p["paired"]["false_disputes"] == {"old_only": 0, "new_only": 1, "both": 0, "p_value": 1.0}


def test_a_fresh_world_is_run_end_to_end(conn):
    rows = cs.run_world(conn, sales_fixture(), world_seed=3, evidence_seed=11)
    assert rows and {"old", "new", "old_rule", "new_rule", "truth_valid"} <= set(rows[0])
    # Every claim gets a verdict either way: the check only ever narrows, never drops, the claim set.
    assert len(rows) == conn.execute("SELECT count(*) FROM eval.gt_deduction").fetchone()[0]
    # A claim the check reclassifies always lands on "undecided" (a request), never "accept": the check
    # only ever demotes a would-be dispute, it cannot manufacture support for one (docs/decisions.md 126).
    for x in rows:
        if x["new_rule"].endswith("_invoice_inconsistent"):
            assert x["new"] == "undecided"
    p = cs.pool(rows)
    assert p["claims"] == len(rows)
