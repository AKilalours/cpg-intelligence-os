from datetime import date, timedelta
from decimal import Decimal

import psycopg
import pytest

from cpgos.finance import deductions as ded
from cpgos.finance.world import build_world
from cpgos.ingest.reference import load_deduction_codes
from tests.test_finance_world import cfg, sales_fixture


# The fixture has one real promotion, which is either over-claimed or duplicated, so
# two worlds are needed to exercise every scan-back rule. Other bad claims are switched on.
@pytest.fixture(params=["overclaim", "duplicate"])
def world(conn, request):
    load_deduction_codes(conn)
    over = 1.0 if request.param == "overclaim" else 0.0
    return build_world(conn, sales_fixture(), cfg(p_promo_overclaim=over, p_promo_duplicate=1.0, p_promo_unsupported=1.0,
                                                  p_false_late_fee=0.3, p_false_shortage_invoice=0.3))


def _truth(conn):
    return {d: (v, Decimal(va), r) for d, v, va, r in
            conn.execute("SELECT deduction_id, is_valid, valid_amount, reason FROM eval.gt_deduction")}


def test_every_verdict_matches_the_hidden_truth(conn, world):
    truth = _truth(conn)
    got = ded.assess_all(conn)
    assert len(got) == len(truth) > 10
    reasons = {r for _, _, r in truth.values()}
    assert {"valid", "no_agreement", "delivered_on_time", "no_shortage_on_receipt"} <= reasons
    assert {"overclaim", "duplicate"} & reasons
    for a in got:
        is_valid, valid_amount, reason = truth[a.deduction_id]
        assert a.recoverable == a.amount - valid_amount, (a.claim_number, a.rule, reason, a.evidence)
        assert (a.verdict == "valid") == is_valid, (a.claim_number, a.rule, reason)


@pytest.fixture
def dup_world(conn):
    load_deduction_codes(conn)
    return build_world(conn, sales_fixture(), cfg(p_promo_overclaim=0.0, p_promo_duplicate=1.0))


def test_duplicate_is_found_by_arithmetic_not_by_name(conn, dup_world):
    got = {a.deduction_id: a for a in ded.assess_all(conn)}
    dups = [d for d, (_, _, r) in _truth(conn).items() if r == "duplicate"]
    assert dups
    for d in dups:
        a = got[d]
        assert a.rule == "scan_back_duplicate" and a.recoverable == a.amount
        assert any(Decimal(p["already_accepted"]) > 0 for p in a.evidence["promotions"])


def test_engine_role_cannot_read_the_answer_key(conn, world):
    with conn.transaction():
        conn.execute("SET LOCAL ROLE cpgos_engine")
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute("SELECT 1 FROM eval.gt_deduction")


def test_engine_produces_the_same_verdicts_as_engine_role(conn, world):
    # The validator needs nothing the engine role cannot see.
    plain = [(a.deduction_id, a.recoverable) for a in ded.assess_all(conn)]
    with conn.transaction():
        conn.execute("SET LOCAL ROLE cpgos_engine")
        as_engine = [(a.deduction_id, a.recoverable) for a in ded.assess_all(conn)]
    assert plain == as_engine


def test_save_writes_assessment_calculation_and_audit_and_is_append_only(conn, world):
    got = ded.assess_all(conn)
    assert ded.save(conn, got) == len(got)
    n, linked = conn.execute(
        "SELECT count(*), count(*) FILTER (WHERE calculation_id IS NOT NULL) FROM deduction_assessment").fetchone()
    assert n == linked == len(got)
    audit = conn.execute("SELECT count(*) FROM audit_event WHERE action = 'deduction_assessed'").fetchone()[0]
    assert audit == len(got)
    with pytest.raises(psycopg.errors.RaiseException, match="deduction_assessment is append-only"):
        conn.execute("UPDATE deduction_assessment SET recoverable_amount = 0")


def _a(i, amount, recoverable, deadline, ddate=date(2016, 1, 1)):
    return ded.Assessment(i, f"R-{i}", "WP", "", Decimal(amount), ddate, deadline, "invalid", "x", None, Decimal(recoverable))


def test_queue_puts_urgent_recoverable_claims_first_and_expired_last():
    today = date(2016, 5, 1)
    big_later = _a(1, "900", "900", today + timedelta(days=120))
    small_urgent = _a(2, "100", "100", today + timedelta(days=5))
    expired = _a(3, "5000", "5000", today - timedelta(days=1))
    valid = _a(4, "3000", "0", today + timedelta(days=60))
    tiny = _a(5, "10", "10", today + timedelta(days=2))    # below the cost of a dispute
    order = [a.deduction_id for a in ded.queue([big_later, small_urgent, expired, valid, tiny], today)]
    assert order[:2] == [2, 1]
    assert set(order[2:]) == {3, 4, 5}


def test_prioritization_recovers_at_least_as_much_as_simple_orders(conn, world):
    got = ded.assess_all(conn)
    truth = {d: Decimal(a) - Decimal(v) for d, a, v in conn.execute(
        "SELECT g.deduction_id, d.amount, g.valid_amount FROM eval.gt_deduction g JOIN deduction d USING (deduction_id)")}
    start = min(a.deduction_date for a in got)
    end = conn.execute("SELECT max(as_of_date) FROM world_clock").fetchone()[0]
    res = {p: ded.simulate_recovery(got, truth, p, 1, start, end) for p in ded.POLICIES}
    eng = Decimal(res["engine"]["recovered"])
    assert eng >= Decimal(res["largest_amount"]["recovered"])
    assert eng >= Decimal(res["oldest_first"]["recovered"])
    assert res["engine"]["false_disputes"] == 0


def test_evaluation_replays_after_reconcile_and_report_is_hidden_from_engine(conn, dup_world):
    from cpgos.finance import cashapp
    from cpgos.finance.evaluate import phase2a_report, save_report
    before = phase2a_report(conn)
    first = cashapp.match_all(conn, "full")
    cashapp.apply(conn, first)
    ded.save(conn, ded.assess_all(conn))
    # Only cash that was unmatched is retried (once other invoices are paid, an ambiguous
    # amount can become unique)...
    unmatched = {m.remittance_line_id for m in first if m.decision == "unmatched"}
    assert {m.remittance_line_id for m in cashapp.match_all(conn, "full")} <= unmatched
    after = phase2a_report(conn)                           # ...but evaluation replays from a clean slate
    assert after["cash_application"] == before["cash_application"]
    assert after["deductions"] == before["deductions"]
    save_report(conn, after, "test")
    with conn.transaction():
        conn.execute("SET LOCAL ROLE cpgos_engine")
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute("SELECT 1 FROM eval.report")


def test_reconcile_twice_writes_nothing_new(conn, dup_world):
    # Regression: running reconcile a second time wrote a second, identical
    # assessment, calculation, and audit event for every deduction.
    got = ded.assess_all(conn)
    assert ded.save(conn, got) == len(got)
    counts = lambda: conn.execute(
        """SELECT (SELECT count(*) FROM deduction_assessment), (SELECT count(*) FROM calculation),
                  (SELECT count(*) FROM audit_event)""").fetchone()
    before = counts()
    assert ded.save(conn, ded.assess_all(conn)) == 0
    assert counts() == before


# ---------- imperfect evidence (fix for a circular test) ----------

from cpgos.finance import evidence as EV  # noqa: E402


def test_evidence_damage_is_logged_once_and_hidden_from_the_engine(conn, dup_world):
    cfg = EV.EvidenceConfig(p_pos_week_missing=0.2, p_receipt_missing=0.2, p_delivery_date_missing=0.2,
                            p_claim_store_missing=0.2)
    rep = EV.degrade(conn, cfg)
    assert rep["changes"] > 0 and rep["pos_weeks"]["missing"] > 0
    assert EV.degrade(conn, cfg)["already_applied"] is True                       # once per world
    n = conn.execute("SELECT count(*) FROM eval.gt_evidence").fetchone()[0]
    assert n == rep["changes"]
    with conn.transaction():
        conn.execute("SET LOCAL ROLE cpgos_engine")
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute("SELECT 1 FROM eval.gt_evidence")


def test_missing_evidence_gives_needs_evidence_never_a_dispute(conn, dup_world):
    EV.degrade(conn, EV.EvidenceConfig(p_pos_week_missing=1.0, p_receipt_missing=1.0, p_delivery_date_missing=1.0,
                                       p_pos_week_restated=0, p_promo_missing=0, p_promo_end_shifted=0, p_claim_store_missing=0))
    truth = {d: v for d, v in conn.execute("SELECT deduction_id, is_valid FROM eval.gt_deduction")}
    got = ded.assess_all(conn)
    # With every POS week, receipt, and delivery date gone, nothing about scan-backs, shortages,
    # or late fees can be proven: none of those claims may be approved or disputed.
    for a in got:
        if a.rule.startswith(("scan_back", "shortage", "late_fee")) and not a.rule.endswith("no_agreement"):
            assert a.verdict == "needs_evidence", (a.claim_number, a.rule)
    assert any(a.rule == "scan_back_pos_incomplete" for a in got)
    assert not any(a.verdict in ("invalid", "partially_valid") and truth[a.deduction_id] for a in got
                   if not a.rule.endswith("no_agreement"))


def test_restatement_tolerance_is_proportional():
    # Regression: a $1.00 floor approved over-claims of 20-100% on claims under $4.
    assert ded.SCAN_BACK_TOLERANCE_MIN <= Decimal("0.05")
    tol = lambda amount: max(ded.SCAN_BACK_TOLERANCE_MIN, (amount * ded.SCAN_BACK_TOLERANCE_PCT).quantize(Decimal("0.01")))
    assert tol(Decimal("3.68")) == Decimal("0.11")          # a $0.92 over-claim is not "within tolerance"
    assert tol(Decimal("262.08")) == Decimal("7.86")        # a 3% POS restatement is


def test_iso_week_count():
    assert ded._iso_weeks(date(2015, 3, 2), date(2015, 3, 8)) == 1
    assert ded._iso_weeks(date(2015, 3, 2), date(2015, 3, 29)) == 4
    assert ded._iso_weeks(date(2015, 3, 3), date(2015, 3, 8)) == 0


# ---------- invoice-consistency check (docs/decisions.md 126) ----------

def _shortage_claim(conn) -> int:
    did = conn.execute("""SELECT d.deduction_id FROM deduction d JOIN deduction_code c USING (deduction_code_id)
                         WHERE c.code = 'IA' AND upper(d.raw_reason) LIKE '%SHORT%' LIMIT 1""").fetchone()
    assert did, "scenario did not occur"
    return did[0]


def _a_different_store_invoice(conn, true_invoice_id: int) -> int:
    """Another real invoice at a different store, so pointing a claim at it is a genuine collision."""
    store = conn.execute("SELECT store_id FROM invoice WHERE invoice_id = %s", (true_invoice_id,)).fetchone()[0]
    other = conn.execute("SELECT invoice_id FROM invoice WHERE store_id != %s LIMIT 1", (store,)).fetchone()
    assert other, "scenario did not occur"
    return other[0]


def test_consistency_check_catches_a_different_store_collision(conn, dup_world):
    did = _shortage_claim(conn)
    true_invoice = conn.execute(
        "SELECT invoice_id FROM invoice WHERE invoice_number = (SELECT raw_invoice_ref FROM deduction WHERE deduction_id = %s)",
        (did,)).fetchone()[0]
    wrong_invoice, wrong_number = conn.execute(
        "SELECT invoice_id, invoice_number FROM invoice WHERE invoice_id = %s", (_a_different_store_invoice(conn, true_invoice),)).fetchone()
    conn.execute("UPDATE deduction SET raw_invoice_ref = %s WHERE deduction_id = %s", (wrong_number, did))

    today = {a.deduction_id: a for a in ded.assess_all(conn, consistency_check=False)}[did]
    checked = {a.deduction_id: a for a in ded.assess_all(conn, consistency_check=True)}[did]
    assert not today.rule.endswith("_invoice_inconsistent")                  # the collision is invisible without the check
    assert checked.rule == "shortage_invoice_inconsistent"
    assert checked.verdict == "needs_evidence" and checked.recoverable == Decimal(0)
    assert checked.evidence["invoice_id"] == wrong_invoice


def test_consistency_check_is_on_by_default(conn, dup_world):
    did = _shortage_claim(conn)
    true_invoice = conn.execute(
        "SELECT invoice_id FROM invoice WHERE invoice_number = (SELECT raw_invoice_ref FROM deduction WHERE deduction_id = %s)",
        (did,)).fetchone()[0]
    wrong_number = conn.execute("SELECT invoice_number FROM invoice WHERE invoice_id = %s",
                                (_a_different_store_invoice(conn, true_invoice),)).fetchone()[0]
    conn.execute("UPDATE deduction SET raw_invoice_ref = %s WHERE deduction_id = %s", (wrong_number, did))
    default = {a.deduction_id: a for a in ded.assess_all(conn)}[did]
    assert default.rule == "shortage_invoice_inconsistent"


def test_an_unknown_store_is_skipped_not_treated_as_a_mismatch():
    """A field the claim does not have (store damaged away) must not make a match look inconsistent on
    that basis -- the check guards against trusting the wrong record, not an incomplete one."""
    ok, why = ded._invoice_consistent(None, (1, "x", 999, date(2016, 5, 1)), "late_fee", None, None,
                                      Decimal("250.00"), date(2016, 5, 15), {"late_shipment_fee": "250"})
    assert ok, why


def test_an_invoice_dated_after_the_deduction_is_inconsistent():
    ok, why = ded._invoice_consistent(None, (1, "x", 5, date(2016, 6, 1)), "late_fee", 5, None,
                                      Decimal("250.00"), date(2016, 5, 1), {})
    assert not ok and why == "invoiced after the deduction was taken"


def test_an_invoice_too_far_before_the_deduction_is_inconsistent():
    ok, why = ded._invoice_consistent(None, (1, "x", 5, date(2016, 1, 1)), "late_fee", 5, None,
                                      Decimal("250.00"), date(2016, 6, 1), {})
    assert not ok and why == "invoiced too long before the deduction"


def test_a_late_fee_far_above_the_published_fee_is_inconsistent():
    ok, why = ded._invoice_consistent(None, (1, "x", 5, date(2016, 5, 1)), "late_fee", 5, None,
                                      Decimal("5000.00"), date(2016, 5, 15), {"late_shipment_fee": "250"})
    assert not ok and why == "claimed amount exceeds the published late fee"


def test_consistency_never_converts_a_dispute_into_an_acceptance(conn, dup_world):
    """The check only ever demotes a would-be dispute to a request; it must never flip a verdict to
    valid on its own (docs/decisions.md 126: 0 of today's false disputes became an acceptance)."""
    did = _shortage_claim(conn)
    true_invoice = conn.execute(
        "SELECT invoice_id FROM invoice WHERE invoice_number = (SELECT raw_invoice_ref FROM deduction WHERE deduction_id = %s)",
        (did,)).fetchone()[0]
    wrong_number = conn.execute("SELECT invoice_number FROM invoice WHERE invoice_id = %s",
                                (_a_different_store_invoice(conn, true_invoice),)).fetchone()[0]
    conn.execute("UPDATE deduction SET raw_invoice_ref = %s WHERE deduction_id = %s", (wrong_number, did))
    checked = {a.deduction_id: a for a in ded.assess_all(conn, consistency_check=True)}[did]
    assert checked.verdict != "valid"
