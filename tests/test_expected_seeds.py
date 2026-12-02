from decimal import Decimal

from cpgos.finance import expected_seeds as es


def _row(reason, amount, expected_pos, flagged, engine_action="accept", world_seed=1, invalid_dollars="0"):
    return {"world_seed": world_seed, "claim": "x", "reason": reason, "is_valid": reason == "valid",
           "amount": amount, "invalid_dollars": invalid_dollars, "engine_action": engine_action,
           "flagged": flagged, "expected_forecast": None, "expected_pos": expected_pos}


def test_pool_scores_only_overclaim_and_valid_reasons():
    rows = [_row("overclaim", "10", "5", True, invalid_dollars="5"),
           _row("no_agreement", "10", None, True),
           _row("duplicate", "10", None, False)]
    p = es.pool(rows)
    assert p["claims_in_scope"] == 1 and p["overclaim_claims"] == 1


def test_pool_base_rate_of_inflated_claims():
    rows = [_row("overclaim", "10", "5", True, invalid_dollars="5"),
           _row("valid", "10", "10", False),
           _row("valid", "10", "10", False),
           _row("valid", "10", "10", False)]
    p = es.pool(rows)
    assert p["base_rate_of_inflated_claims"]["k"] == 1 and p["base_rate_of_inflated_claims"]["n"] == 4


def test_pool_pos_descriptive_flags_independently_of_the_stored_forecast_flag():
    # Stored "flagged" (forecast-based) says False, but the POS-based check at the same margin should
    # independently flag this claim since amount clears expected_pos by more than the margin.
    rows = [_row("overclaim", "100", "50", False, invalid_dollars="50")]
    out = es.pool_pos_descriptive(rows, Decimal("0.30"))
    assert out["precision"]["k"] == 1 and out["recall"]["k"] == 1


def test_pool_pos_descriptive_excludes_rows_with_no_expected_pos():
    rows = [_row("overclaim", "100", None, False, invalid_dollars="50")]
    out = es.pool_pos_descriptive(rows, Decimal("0.30"))
    assert out["claims_scored"] == 0
