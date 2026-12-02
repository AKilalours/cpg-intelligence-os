"""Expected deductions from the plan (docs/decisions.md 130): for a scan-back claim with a real
promotion on file, what the claim should be, two ways -- the engine's own POS-based support (restated,
not recomputed), and the promotion's allowance times the forecaster's own units, known before any POS
data or the claim itself exists. A claim whose amount clears the forecast expectation by more than a
margin is flagged, independently of the engine's own verdict.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal

import numpy as np
import psycopg

from cpgos.forecast import data as fdata
from cpgos.forecast import gbm
from cpgos.forecast.models import ses
from cpgos.money import Money

EXPECTED_VERSION = "expected-1.0.0"
MARGIN = Decimal("0.30")   # chosen on development simulated ledgers (docs/decisions.md 130), before scoring

# Scan-back rules that found at least one real promotion on file -- excludes scan_back_no_agreement and
# scan_back_missing_fields, which have no terms to expect anything from (docs/decisions.md 130). A claim
# outside this set has no business being flagged against a forecast expectation at all.
SCAN_BACK_WITH_PROMOTION = {"scan_back_overclaim", "scan_back_within_tolerance", "scan_back_supported",
                            "scan_back_duplicate", "scan_back_pos_incomplete"}


@dataclass
class Expectation:
    deduction_id: int
    claim_number: str
    amount: Decimal
    expected_pos: Decimal | None
    expected_forecast: Decimal | None
    flagged: bool


def _series_index(w: fdata.Weekly) -> dict[tuple[str, str], int]:
    return {(it, st): i for i, (it, st) in enumerate(zip(w.item, w.store))}


def _origin(weeks: list[date], start: date) -> int | None:
    """Column index of the first week on or after `start`: history strictly before this is all the
    forecast is allowed to see. None if `start` is before the cached series even begins (no history)."""
    for i, wk in enumerate(weeks):
        if wk >= start:
            return i if i > 0 else None
    return None


def forecast_units(w: fdata.Weekly, idx: dict[tuple[str, str], int], item: str, store: str,
                   start: date, end: date) -> float | None:
    """Forecast units summed over the ISO weeks from `start` to `end`, using only history before the
    promotion's own start week. None when the (item, store) pair or the history is not available --
    never a zero (decision 1): a zero expectation would flag every claim on that SKU as infinite."""
    key = (item, store)
    if key not in idx:
        return None
    o = _origin(w.weeks, start)
    if o is None:
        return None
    n_weeks = max(1, (end - start).days // 7 + 1)
    H = w.units[idx[key]:idx[key] + 1, :o]
    if np.isnan(H).all():
        return None
    fc = ses(H, n_weeks)[0]
    return float(np.sum(fc))


def forecast_units_lgbm(w: fdata.Weekly, idx: dict[tuple[str, str], int], item: str, store: str,
                        start: date, end: date, cache: dict[int, np.ndarray]) -> float | None:
    """Same contract as forecast_units, using the shipped global LightGBM model (cpgos/forecast/gbm.py)
    instead of SES -- it already has features for a brand's own planned price and calendar, the signal
    a promotional lift needs that a plain level smoother cannot see. `cache`: origin -> (series, HORIZON)
    forecast, shared across every claim in one run so the same origin is never retrained twice."""
    key = (item, store)
    if key not in idx:
        return None
    o = _origin(w.weeks, start)
    if o is None:
        return None
    n_weeks = (end - start).days // 7 + 1
    if n_weeks > fdata.HORIZON:
        return None   # the shipped model forecasts HORIZON weeks ahead only; a longer promo is out of scope
    if np.isnan(w.units[idx[key], :o]).all():
        return None
    if o not in cache:
        cache[o] = gbm.lgbm(w.upto(o), o)
    return float(np.sum(cache[o][idx[key], :n_weeks]))


def _promotion_terms(conn: psycopg.Connection, partner_id: int, store_id: int, sku_id: int,
                     p0: date, p1: date) -> list[tuple[Decimal, date, date]]:
    """[(allowance_per_unit, overlap_start, overlap_end), ...] for every real promotion covering the
    claim's period -- the same join deductions.py uses to decide, read again here only to get the
    terms, not to consume or re-score anything."""
    return conn.execute(
        """SELECT p.allowance_per_unit, greatest(p.start_date, %s), least(p.end_date, %s)
           FROM observed.promotion p JOIN observed.promotion_sku ps USING (promotion_id)
           WHERE p.partner_id = %s AND p.store_id = %s AND ps.sku_id = %s
             AND p.start_date <= %s AND p.end_date >= %s""",
        (p0, p1, partner_id, store_id, sku_id, p1, p0)).fetchall()


def compute(conn: psycopg.Connection, w: fdata.Weekly, assessments: list, margin: Decimal = MARGIN,
           method: str = "ses") -> list[Expectation]:
    """assessments: the engine's own Assessment objects (cpgos/finance/deductions.py::assess_all). Only
    claims whose rule found a real promotion (SCAN_BACK_WITH_PROMOTION) are in scope -- a claim with no
    agreement at all has no terms to expect anything from, and must never be silently treated as an
    expectation of $0 (docs/decisions.md 130: that would flag every such claim for the wrong reason).
    method: "ses" (no training, $0, default) or "lgbm" (the shipped global model, decision 130's design
    comparison -- retrained per unique origin, cached within this call)."""
    supported = {a.deduction_id: a.supported for a in assessments
                if a.rule in SCAN_BACK_WITH_PROMOTION and a.supported is not None}
    idx = _series_index(w)
    lgbm_cache: dict[int, np.ndarray] = {}
    rows = conn.execute(
        """SELECT d.deduction_id, d.claim_number, d.amount, d.partner_id, d.store_id, d.sku_id,
                  d.period_start, d.period_end, st.external_code, p.sku_code
           FROM observed.deduction d JOIN store st ON st.store_id = d.store_id
                JOIN product p ON p.sku_id = d.sku_id
           WHERE d.deduction_id = ANY(%s)""", (list(supported),)).fetchall()
    out = []
    for did, claim, amount, partner, store_id, sku_id, p0, p1, store_code, sku_code in rows:
        amount = Decimal(amount)
        terms = _promotion_terms(conn, partner, store_id, sku_id, p0, p1)
        total, any_missing = Money.of(0), False
        for allowance, lo, hi in terms:
            if method == "lgbm":
                units = forecast_units_lgbm(w, idx, sku_code, store_code, lo, hi, lgbm_cache)
            else:
                units = forecast_units(w, idx, sku_code, store_code, lo, hi)
            if units is None:
                any_missing = True
                continue
            total = total + Money.of(allowance).times(round(units))
        # A partial sum (some terms' forecast missing) would understate the expectation and risk a
        # false flag; treated as unavailable entirely, same as decision 1's never-zero-fill rule.
        expected_forecast = None if any_missing else total.amount
        flagged = expected_forecast is not None and amount > expected_forecast * (1 + margin)
        out.append(Expectation(did, claim, amount, supported.get(did), expected_forecast, flagged))
    return out
