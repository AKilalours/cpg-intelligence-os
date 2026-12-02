from datetime import date, timedelta
from decimal import Decimal

import numpy as np
import pytest

from cpgos.finance import deductions as ded
from cpgos.finance import expected as exp
from cpgos.finance.world import build_world
from cpgos.forecast.data import Weekly
from cpgos.ingest.reference import load_deduction_codes
from tests.test_finance_world import cfg, sales_fixture


def _weekly(units: np.ndarray, weeks: list[date], item="FOODS_1_001", store="CA_1") -> Weekly:
    n = units.shape[0]
    return Weekly(units, np.full_like(units, np.nan), weeks,
                  np.array([item] * n), np.array([store] * n), np.array(["FOODS"] * n), np.array(["FOODS_1"] * n))


def test_origin_is_the_week_the_promotion_starts_not_after():
    weeks = [date(2015, 1, 5), date(2015, 1, 12), date(2015, 1, 19), date(2015, 1, 26)]
    assert exp._origin(weeks, date(2015, 1, 19)) == 2
    assert exp._origin(weeks, date(2015, 1, 5)) is None   # no history at all before the first cached week
    assert exp._origin(weeks, date(2015, 2, 2)) is None   # past the end of the cached series


def test_forecast_units_is_none_without_history_or_a_known_series():
    weeks = [date(2015, 1, 5) for _ in range(5)]
    w = _weekly(np.array([[10.0, 10.0, 10.0, 10.0, np.nan]]), weeks)
    assert exp.forecast_units(w, exp._series_index(w), "UNKNOWN_SKU", "CA_1", date(2015, 1, 5), date(2015, 1, 5)) is None
    assert exp.forecast_units(w, exp._series_index(w), "FOODS_1_001", "CA_1", weeks[0], weeks[0]) is None


def test_forecast_units_sums_a_level_forecast_over_the_promo_weeks():
    weeks = [date(2015, 1, 5) + timedelta(days=7 * i) for i in range(6)]
    units = np.array([[10.0, 10.0, 10.0, 10.0, np.nan, np.nan]])   # last two weeks are the promo, unknown yet
    w = _weekly(units, weeks)
    idx = exp._series_index(w)
    got = exp.forecast_units(w, idx, "FOODS_1_001", "CA_1", weeks[4], weeks[5])
    assert got is not None and 15 < got < 25   # ~2 weeks at a level near 10/week


@pytest.fixture
def world(conn):
    load_deduction_codes(conn)
    return build_world(conn, sales_fixture(), cfg(p_promo_overclaim=1.0))


def test_compute_flags_the_real_overclaim_and_not_a_valid_claim(conn, world):
    from cpgos.forecast import data as fdata
    assessed = ded.assess_all(conn)
    assert any(a.rule in exp.SCAN_BACK_WITH_PROMOTION for a in assessed)
    w = fdata.load()
    rows = exp.compute(conn, w, assessed)
    truth = {d: r for d, r in conn.execute("SELECT deduction_id, reason FROM eval.gt_deduction")}
    by_truth = {}
    for r in rows:
        by_truth.setdefault(truth.get(r.deduction_id), []).append(r)
    if "overclaim" in by_truth:
        assert any(r.flagged for r in by_truth["overclaim"]), "a real overclaim was never flagged"
    if "valid" in by_truth:
        assert all(not r.flagged for r in by_truth["valid"] if r.expected_forecast is not None), \
            "a genuinely valid claim was flagged"


def test_a_claim_with_no_agreement_is_never_in_scope(conn, world):
    """No promotion on file means no terms to expect anything from -- it must never be treated as an
    expectation of $0, which would flag it for the wrong reason (docs/decisions.md 130)."""
    from cpgos.forecast import data as fdata
    assessed = ded.assess_all(conn)
    no_agreement_ids = {a.deduction_id for a in assessed if a.rule == "scan_back_no_agreement"}
    w = fdata.load()
    rows = exp.compute(conn, w, assessed)
    assert not ({r.deduction_id for r in rows} & no_agreement_ids)


def test_a_claim_outside_scope_is_not_in_compute_output(conn, world):
    from cpgos.forecast import data as fdata
    w = fdata.load()
    rows = exp.compute(conn, w, [])
    assert rows == []
