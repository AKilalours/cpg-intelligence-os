"""The findings memo quotes only numbers that scripts/analyst_extract.py measured from the dbt marts."""

from __future__ import annotations

import csv
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MEMO = (ROOT / "docs" / "analyst" / "findings.md").read_text()
F = json.loads((ROOT / "docs" / "analyst" / "findings.json").read_text())


def usd(x):
    return f"${x:,.2f}"


def pct(x, d=1):
    return f"{x * 100:.{d}f}%"


def test_every_memo_number_matches_the_measured_file():
    expected = [
        F["as_of"], f"{F['window_closed_claims']} of {F['claims']}", usd(F["window_closed_claimed"]),
        usd(F["window_closed_recoverable"]), f"| {F['queue_claims']} |", usd(F["queue_recoverable"]),
        f"{F['queue_due_within_21_days']} of the {F['queue_claims']}", f"{F['over_apply_invoices']} proposed",
        usd(F["over_apply_amount"]), pct(F["collected_share"], 2), usd(F["wi_foods_snap_high"]),
        usd(F["wi_foods_snap_none"]), pct(F["wi_foods_snap_lift"]), f"Texas {pct(F['tx_foods_snap_lift'])}",
        f"California {pct(F['ca_foods_snap_lift'])}", pct(F["wi_foods_error_prior_4wk_avg"], 2),
        pct(F["error_prior_4wk_avg"], 2), pct(F["error_same_week_last_year"], 2), f"{F['claims']} deduction claims",
    ]
    missing = [e for e in expected if e not in MEMO]
    assert not missing, f"memo and findings.json disagree on: {missing}"


def test_memo_says_the_ledger_is_simulated_and_uses_no_long_dashes():
    assert "finance ledger is simulated" in MEMO and "Sales are real" in MEMO
    assert "\u2014" not in MEMO


def test_dashboard_extracts_agree_with_the_findings():
    src = ROOT / "dashboard" / "sources" / "cpg"
    queue = list(csv.DictReader(open(src / "dispute_queue.csv")))
    assert len(queue) == F["queue_claims"]
    assert [int(r["queue_position"]) for r in queue] == list(range(1, len(queue) + 1))
    assert round(sum(float(r["recoverable_amount"]) for r in queue), 2) == F["queue_recoverable"]
    over = list(csv.DictReader(open(src / "over_apply.csv")))
    assert round(sum(float(r["would_pay_twice"]) for r in over), 2) == F["over_apply_amount"]
