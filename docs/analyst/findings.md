# Three findings for a brand selling through KeHE into Walmart

Northfield Pantry Co., 60 FOODS items, 10 Walmart stores (CA, TX, WI), as of 2016-05-22.
**Sales are real** (Walmart M5, weekly units times shelf price). **The finance ledger is simulated** on those
sales: invoices, payments, remittances and 314 deduction claims are generated (seed 7), then reconciled by the
engines in this repo. Every number below is measured by the dbt marts in `dbt/models/marts/analysis/` and written
to `docs/analyst/findings.json` by `scripts/analyst_extract.py`; `tests/test_analyst_findings.py` fails if this
page and that file disagree. Dashboard: `dashboard/` (Evidence).

## 1. Most claims were never disputed in time, and the window is the cost

| | Claims | Claimed | Recoverable |
|---|---|---|---|
| Past the 180-day dispute window | 251 of 314 | $29,246.97 | $2,795.69 |
| Still disputable | 23 | | $1,511.97 |

The recoverable money in closed windows is gone. 2 of the 23 open claims close within 21 days.
`mart_deduction_aging` orders the 23 by deadline, with a running total of what each one recovers.

**What to do:** work the queue in deadline order this week, then review new claims within 30 days of arrival so
no recoverable claim reaches its deadline unread.

## 2. Seven proposed cash matches would pay invoices twice

Approved cash covers 82.98% of billing. Beside it, 7 proposed matches worth **$14,367.60** point at invoices that
are already fully paid. The matcher holds them at 0.5 confidence ("exact, but that invoice is already fully
applied"), so nothing is posted yet, but one click of approval would double-pay. `fct_invoice_payments` now counts
only approved cash as collected and flags `proposal_would_over_apply`.

**What to do:** block approval of any match that takes an invoice past 100%, and send those 7 to a person to
find the invoice the cash was really for.

## 3. In Wisconsin, FOODS sales follow the SNAP calendar

Over the last 52 full weeks, FOODS weeks with 4 or more SNAP benefit days averaged **$166,784.19** in Wisconsin,
against $129,360.17 in weeks with none: **28.9%** higher (Texas 12.3%, California 5.9%). That swing makes
Wisconsin FOODS the hardest series to forecast: a last-4-weeks average misses it by 11.82% a week, against 5.35%
across all 9 state and category series (same week last year misses by 13.97%). This is a comparison of weeks,
not an experiment; the gap is consistent with when benefits are paid.

**What to do:** plan Wisconsin and Texas FOODS shipments around SNAP weeks, and measure any promotion against
SNAP-matched weeks, or a promotion that lands in a SNAP week will look like lift it did not cause.
