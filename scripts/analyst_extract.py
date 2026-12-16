"""Export the analyst marts to the dashboard and measure the numbers in the findings memo.

Usage:
    python scripts/analyst_extract.py     # after `make dbt`: writes dashboard/sources/cpg/*.csv and docs/analyst/findings.json

Reads only the dbt marts in analytics_marts (built as cpgos_analytics), plus the M5 calendar's SNAP days
(data/raw/m5/calendar.csv, the same file the forecasting code reads). Every number in docs/analyst/findings.md
comes from findings.json, and tests/test_analyst_findings.py fails if the memo and the file disagree.
Requires CPGOS_DATABASE_URL, a completed `make load-m5`, `finance.py world`, `finance.py reconcile` and `make dbt`.
"""

from __future__ import annotations

import csv
import json
import os
import sys
from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "dashboard" / "sources" / "cpg"
FINDINGS = ROOT / "docs" / "analyst" / "findings.json"
CALENDAR = ROOT / "data" / "raw" / "m5" / "calendar.csv"
M = "analytics_marts."

QUERIES = {
    "kpis": f"""
        SELECT (SELECT as_of FROM {M}mart_deduction_aging LIMIT 1) AS as_of,
               (SELECT count(*) FROM {M}mart_deduction_aging) AS claims,
               (SELECT sum(amount) FROM {M}mart_deduction_aging) AS claimed,
               (SELECT sum(recoverable_amount) FROM {M}mart_deduction_aging) AS recoverable,
               (SELECT count(*) FROM {M}fct_invoice_payments) AS invoices,
               (SELECT sum(total_amount) FROM {M}fct_invoice_payments) AS invoiced,
               (SELECT sum(matched_cash) FROM {M}fct_invoice_payments) AS collected""",
    "aging_by_window": f"""
        SELECT window_state, count(*) AS claims, sum(amount) AS claimed, sum(recoverable_amount) AS recoverable
        FROM {M}mart_deduction_aging GROUP BY 1 ORDER BY 2 DESC""",
    "aging_by_bucket": f"""
        SELECT age_bucket, age_bucket_order, code_family, count(*) AS claims, sum(amount) AS claimed
        FROM {M}mart_deduction_aging GROUP BY 1, 2, 3 ORDER BY 2, 3""",
    "dispute_queue": f"""
        SELECT queue_position, claim_number, code_family, amount, recoverable_amount, dispute_deadline,
               days_left_to_dispute, recoverable_running_total
        FROM {M}mart_deduction_aging WHERE disputable_now ORDER BY queue_position""",
    "weekly_claims": f"""
        SELECT week_start, code_family, claimed_amount, claimed_4wk_avg, z_score, is_anomaly
        FROM {M}mart_deduction_weekly_anomalies ORDER BY 1, 2""",
    "repeat_claims": f"""
        SELECT claim_number, first_claim_number, code_family, amount, days_since_previous
        FROM {M}mart_repeat_claims WHERE is_repeat ORDER BY claim_number""",
    "store_scorecard": f"""
        SELECT store_code, state, invoices, invoiced_amount, matched_cash, cash_collected_share, invoice_claims,
               invoice_claimed_amount, claims_per_1000_billed, challenged_share_of_claims, rank_claims_per_1000,
               claims_quartile, proposals_that_would_over_apply
        FROM {M}mart_store_scorecard ORDER BY rank_claims_per_1000""",
    "payment_cohorts": f"""
        SELECT invoice_month, invoices, invoiced_amount, collected_by_day_30, collected_by_day_45,
               collected_by_day_60, collected_to_date, cash_awaiting_review
        FROM {M}mart_payment_cohorts ORDER BY 1""",
    "over_apply": f"""
        SELECT invoice_number, store_code, invoice_date, total_amount, matched_cash, cash_awaiting_review,
               matched_cash + cash_awaiting_review - total_amount AS would_pay_twice
        FROM {M}fct_invoice_payments WHERE proposal_would_over_apply ORDER BY invoice_date""",
    "sales_weekly": f"""
        SELECT week_start, state, category, revenue, revenue_4wk_avg, growth_vs_last_year, z_score, is_anomaly
        FROM {M}mart_sales_weekly_trends
        WHERE week_start > (SELECT max(week_start) FROM {M}mart_sales_weekly_trends) - 728 ORDER BY 1, 2, 3""",
    "forecast_backtest": f"""
        SELECT state, category, count(ape_same_week_last_year) AS weeks,
               avg(ape_prior_4wk_avg) AS error_prior_4wk_avg, avg(ape_same_week_last_year) AS error_same_week_last_year,
               avg((ape_prior_4wk_avg < ape_same_week_last_year)::int) AS share_won_by_4wk_avg
        FROM {M}mart_sales_weekly_trends
        WHERE week_start > (SELECT max(week_start) FROM {M}mart_sales_weekly_trends) - 364
          AND ape_same_week_last_year IS NOT NULL AND ape_prior_4wk_avg IS NOT NULL
        GROUP BY 1, 2 ORDER BY 1, 2""",
}


def _plain(v):
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, Decimal):
        return float(round(v, 6))
    if isinstance(v, date):
        return v.isoformat()
    return v


def snap_days_by_week() -> dict[tuple[str, date], int]:
    """SNAP benefit days in each Walmart week (Saturday to Friday, as sales_observation counts weeks)."""
    out: dict[tuple[str, date], int] = defaultdict(int)
    with open(CALENDAR) as f:
        for r in csv.DictReader(f):
            d = date.fromisoformat(r["date"])
            week = d - timedelta(days=(d.weekday() - 5) % 7)
            for s in ("CA", "TX", "WI"):
                out[(s, week)] += int(r[f"snap_{s}"])
    return out


def main() -> int:
    import psycopg

    url = os.environ.get("CPGOS_DATABASE_URL")
    if not url:
        sys.exit("Set CPGOS_DATABASE_URL (see .env)")
    if not CALENDAR.exists():
        sys.exit(f"No M5 calendar at {CALENDAR}: run make download DATASET=m5")
    OUT.mkdir(parents=True, exist_ok=True)
    tables: dict[str, list[dict]] = {}
    with psycopg.connect(url) as conn:
        for name, sql in QUERIES.items():
            cur = conn.execute(sql)
            cols = [c.name for c in cur.description]
            tables[name] = [dict(zip(cols, map(_plain, row))) for row in cur.fetchall()]
        # FOODS revenue in the last 52 full weeks, by how many SNAP days fell in the week.
        snap = snap_days_by_week()
        rows = conn.execute(f"""
            SELECT week_start, state, revenue FROM {M}mart_sales_weekly_trends
            WHERE category = 'FOODS' AND week_start > (SELECT max(week_start) FROM {M}mart_sales_weekly_trends) - 364
        """).fetchall()
    groups: dict[tuple[str, str], list[float]] = defaultdict(list)
    for week, state, revenue in rows:
        n = snap[(state, week)]
        band = "0 SNAP days" if n == 0 else ("1 to 3 SNAP days" if n <= 3 else "4 or more SNAP days")
        groups[(state, band)].append(float(revenue))
    tables["snap_foods"] = [
        {"state": s, "snap_band": b, "weeks": len(v), "avg_weekly_revenue": round(sum(v) / len(v), 2)}
        for (s, b), v in sorted(groups.items())]

    for name, rows in tables.items():
        with open(OUT / f"{name}.csv", "w", newline="") as f:
            w = csv.DictWriter(f, fieldnames=list(rows[0]) if rows else ["empty"], lineterminator="\n")
            w.writeheader()
            w.writerows(rows)

    aging = {r["window_state"]: r for r in tables["aging_by_window"]}
    queue = tables["dispute_queue"]
    over = tables["over_apply"]
    snapf = {(r["state"], r["snap_band"]): r["avg_weekly_revenue"] for r in tables["snap_foods"]}
    fb = tables["forecast_backtest"]
    weeks = sum(r["weeks"] for r in fb)
    k = tables["kpis"][0]
    findings = {
        "as_of": k["as_of"], "claims": k["claims"], "claimed": round(k["claimed"], 2),
        "window_closed_claims": aging["window_closed"]["claims"],
        "window_closed_claimed": round(aging["window_closed"]["claimed"], 2),
        "window_closed_recoverable": round(aging["window_closed"]["recoverable"], 2),
        "queue_claims": len(queue),
        "queue_recoverable": round(sum(r["recoverable_amount"] for r in queue), 2),
        "queue_due_within_21_days": sum(1 for r in queue if r["days_left_to_dispute"] <= 21),
        "over_apply_invoices": len(over),
        "over_apply_amount": round(sum(r["would_pay_twice"] for r in over), 2),
        "collected_share": round(k["collected"] / k["invoiced"], 4),
        "wi_foods_snap_high": snapf[("WI", "4 or more SNAP days")],
        "wi_foods_snap_none": snapf[("WI", "0 SNAP days")],
        "wi_foods_snap_lift": round(snapf[("WI", "4 or more SNAP days")] / snapf[("WI", "0 SNAP days")] - 1, 4),
        "ca_foods_snap_lift": round(snapf[("CA", "4 or more SNAP days")] / snapf[("CA", "0 SNAP days")] - 1, 4),
        "tx_foods_snap_lift": round(snapf[("TX", "4 or more SNAP days")] / snapf[("TX", "0 SNAP days")] - 1, 4),
        "backtest_weeks": weeks,
        "error_prior_4wk_avg": round(sum(r["error_prior_4wk_avg"] * r["weeks"] for r in fb) / weeks, 4),
        "error_same_week_last_year": round(sum(r["error_same_week_last_year"] * r["weeks"] for r in fb) / weeks, 4),
        "wi_foods_error_prior_4wk_avg": round(next(r["error_prior_4wk_avg"] for r in fb
                                                   if (r["state"], r["category"]) == ("WI", "FOODS")), 4),
    }
    FINDINGS.parent.mkdir(parents=True, exist_ok=True)
    FINDINGS.write_text(json.dumps(findings, indent=2) + "\n")
    print(f"wrote {len(tables)} files to {OUT.relative_to(ROOT)} and {FINDINGS.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
