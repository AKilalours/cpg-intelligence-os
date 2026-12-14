"""Independent checks on the context layer (docs/decisions.md 142).

`leaks` re-reads every record the context service returned from its own table and compares that record's raw
event date with the as-of day. It shares no SQL with cpgos/context.py, so a wrong filter there cannot hide here.
`completeness` counts what should have been returned in a differently written query, so an empty answer fails.
`agent_reads_unknown` asks the same question of today's fixed agent: at the moment a claim arrived, did the
records its tools read (same tables, same date windows as cpgos/agent/tools.py) already exist?
"""

from __future__ import annotations

from datetime import date, timedelta

import psycopg

from cpgos.agent.tools import PRIOR_WEEKS

WEEK_END = 6               # a week's last day, its event date; arrival rules (context.py) are later still


def leaks(conn: psycopg.Connection, ctx: dict) -> list[str]:
    """Records in a context answer whose own event date is after the as-of day. Must be empty."""
    a = date.fromisoformat(ctx["as_of"])
    src = {s["key"]: s for s in ctx["sources"]}
    out = []
    for r in src["pos"]["rows"] + src["prices"]["rows"]:
        if date.fromisoformat(r["week"]) + timedelta(days=WEEK_END) > a:
            out.append(f"week {r['week']} ends after {a}")
    for r in src["promotions"]["rows"]:
        (d,) = conn.execute("SELECT start_date FROM promotion WHERE promotion_id = %s", (r["promotion_id"],)).fetchone()
        if d > a:
            out.append(f"promotion {r['promotion_id']} starts {d}")
    for r in src["invoice"]["rows"]:
        for (d,) in conn.execute("SELECT invoice_date FROM invoice WHERE invoice_number = %s", (r["invoice"],)).fetchall():
            if d > a:
                out.append(f"invoice {r['invoice']} dated {d}")
    for r in src["delivery"]["rows"]:
        if r["delivered"] is not None and date.fromisoformat(r["delivered"]) > a:
            out.append(f"delivery on {r['delivered']}")
    for r in src["earlier_claims"]["rows"]:
        (d,) = conn.execute("SELECT deduction_date FROM deduction WHERE claim_number = %s", (r["claim"],)).fetchone()
        if d >= a:
            out.append(f"claim {r['claim']} arrived {d}")
    return out


def completeness(conn: psycopg.Connection, ctx: dict) -> list[str]:
    """POS weeks and earlier claims: the answer's count must equal an independent count of what was known."""
    a = date.fromisoformat(ctx["as_of"])
    src = {s["key"]: s for s in ctx["sources"]}
    c = conn.execute("""SELECT o.deduction_id, o.partner_id, o.sku_id, o.raw_invoice_ref, o.deduction_date,
                               o.period_start, o.store_id
                        FROM investigation_case k JOIN observed.deduction o USING (deduction_id)
                        WHERE k.case_id = %s""", (ctx["case_id"],)).fetchone()
    did, partner, sku, ref, arrived, p0, store = c
    out = []
    if sku is not None and store is not None:
        first = (p0 or arrived) - timedelta(weeks=8)
        last_week = a - timedelta(days=9)               # the latest week start whose feed had arrived by `a`
        (n,) = conn.execute("""SELECT count(*) FROM observed.retailer_pos_week WHERE store_id = %s AND sku_id = %s
                               AND week_start BETWEEN %s AND %s""", (store, sku, first, last_week)).fetchone()
        if n != src["pos"]["count"]:
            out.append(f"POS weeks: {src['pos']['count']} returned, {n} known")
    ref = (ref or "").upper()
    (n,) = conn.execute("""SELECT count(*) FROM observed.deduction e WHERE e.partner_id = %s AND e.deduction_id <> %s
                           AND e.deduction_date <= %s - 1
                           AND (e.sku_id = %s OR (%s <> '' AND upper(e.raw_invoice_ref) = %s))""",
                        (partner, did, a, sku, ref, ref)).fetchone()
    if n != src["earlier_claims"]["count"]:
        out.append(f"earlier claims: {src['earlier_claims']['count']} returned, {n} known")
    return out


def agent_reads_unknown(conn: psycopg.Connection, case_id: int) -> list[str]:
    """What today's agent's tools would read for this claim that had not arrived when the claim did."""
    c = conn.execute("""SELECT o.deduction_id, o.claim_number, o.partner_id, o.sku_id, o.store_id, o.deduction_date,
                               o.period_start, o.period_end, o.raw_invoice_ref
                        FROM investigation_case k JOIN observed.deduction o USING (deduction_id)
                        WHERE k.case_id = %s""", (case_id,)).fetchone()
    did, claim, partner, sku, store, arrived, p0, p1, ref = c
    out = []
    if sku is not None and p0 and p1:
        (n,) = conn.execute("""SELECT count(*) FROM observed.promotion p JOIN observed.promotion_sku ps USING (promotion_id)
                               WHERE p.partner_id = %s AND ps.sku_id = %s AND p.start_date <= %s AND p.end_date >= %s
                                 AND p.start_date > %s""", (partner, sku, p1, p0, arrived)).fetchone()
        if n:
            out.append(f"{n} promotion(s) not yet started")
        if store is not None:
            (n,) = conn.execute("""SELECT count(*) FROM observed.retailer_pos_week WHERE store_id = %s AND sku_id = %s
                                   AND week_start BETWEEN %s AND %s AND week_start + 9 > %s""",
                                (store, sku, p0, p1, arrived)).fetchone()
            if n:
                out.append(f"{n} POS week(s) whose feed had not arrived")
            (n,) = conn.execute("""SELECT count(*) FROM sales_observation WHERE granularity = 'week' AND store_id = %s
                                   AND sku_id = %s AND obs_date BETWEEN %s AND %s AND shelf_price IS NOT NULL
                                   AND obs_date + 9 > %s""",
                                (store, sku, p0 - timedelta(days=7 * (PRIOR_WEEKS + 1)), p1, arrived)).fetchone()
            if n:
                out.append(f"{n} shelf-price week(s) whose feed had not arrived")
    if ref:
        for inv, d, delivered in conn.execute(
                """SELECT i.invoice_id, i.invoice_date, s.delivered_date FROM invoice i
                   LEFT JOIN observed.shipment s USING (invoice_id)
                   WHERE i.partner_id = %s AND upper(i.invoice_number) = upper(%s)""", (partner, ref)).fetchall():
            if d > arrived:
                out.append(f"invoice dated {d}")
            if delivered is not None and delivered > arrived:
                out.append(f"delivery on {delivered}")
    # accepted_against / accepted_against_invoice: claims numbered before this one, tied to the same
    # promotions or the same invoice. The number orders claims; it is not proof one arrived first.
    promos = [r[0] for r in conn.execute(
        """SELECT p.promotion_id FROM observed.promotion p JOIN observed.promotion_sku ps USING (promotion_id)
           WHERE p.partner_id = %s AND ps.sku_id = %s AND p.start_date <= %s AND p.end_date >= %s""",
        (partner, sku, p1, p0)).fetchall()] if sku is not None and p0 and p1 else []
    (n,) = conn.execute("""
        WITH latest AS (SELECT DISTINCT ON (deduction_id) deduction_id, evidence
                        FROM deduction_assessment ORDER BY deduction_id, assessment_id DESC)
        SELECT count(*) FROM observed.deduction e JOIN latest l USING (deduction_id)
        WHERE e.partner_id = %s AND e.claim_number < %s AND e.deduction_date >= %s
          AND ((%s <> '' AND upper(e.raw_invoice_ref) = upper(%s))
               OR EXISTS (SELECT 1 FROM jsonb_array_elements(coalesce(l.evidence->'promotions', '[]')) x
                          WHERE (x->>'promotion_id')::bigint = ANY(%s)))""",
                        (partner, claim, arrived, ref or "", ref or "", promos)).fetchone()
    if n:
        out.append(f"{n} earlier-numbered claim(s) on the same promotion or invoice that arrived the same day or later")
    return out
