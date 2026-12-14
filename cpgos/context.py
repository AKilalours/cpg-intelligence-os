"""The context layer: what an investigator may know about a case, as of a time (docs/decisions.md 142).

Example: claim R-0000268 arrived on 2016-03-02. Asked "as of 2016-03-02", the service returns the POS weeks
whose feed had arrived by then (week start + 9 days), the promotions that had started, the invoice if it was
issued, the delivery if it had happened, earlier claims that arrived before that day, and the agreement terms.
Asked "as of 2016-01-15", it returns less, and says how stale each source was.

Read with the agent's own role (cpgos_agent), so it sees the damaged evidence a supplier really has, never the
truth under it (migrations 0019 and 0020). Every query filters on the availability rule in SQL; nothing is
fetched and then trimmed, so a future record never even leaves the database.
"""

from __future__ import annotations

from datetime import date, timedelta

import psycopg
from psycopg.rows import dict_row, tuple_row

CONTEXT_VERSION = "context-1.0.0"
WEEK_CLOSES = 6            # days from a Walmart week's first day to its last
FEED_LAG = 3               # days after a week closes before its POS feed arrives (assumed; decision 142)
POS_KNOWN = WEEK_CLOSES + FEED_LAG
LOOKBACK = timedelta(weeks=8)
EARLIER_SHOWN = 10

RULES = {
    "pos": f"week start + {POS_KNOWN} days (week closes, then a {FEED_LAG}-day feed lag)",
    "prices": f"week start + {POS_KNOWN} days (same weekly feed)",
    "promotions": "its start date",
    "invoice": "its invoice date",
    "delivery": "the delivered date",
    "earlier_claims": "its deduction date, before the as-of day",
    "terms": "no date on file",
}
LABELS = {"pos": "POS weeks", "prices": "Shelf prices", "promotions": "Promotions on file", "invoice": "Invoice",
          "delivery": "Delivery and receipt", "earlier_claims": "Earlier claims", "terms": "Agreement terms"}


def _iso(v):
    return v.isoformat() if isinstance(v, date) else v


def _money(v):
    return None if v is None else str(v)


def default_as_of(conn: psycopg.Connection, case_id: int) -> date | None:
    r = conn.execute("""SELECT d.deduction_date FROM investigation_case c JOIN deduction d USING (deduction_id)
                        WHERE c.case_id = %s""", (case_id,)).fetchone()
    return None if r is None else (r[0] if isinstance(r, tuple) else r["deduction_date"])


def assemble(conn: psycopg.Connection, case_id: int, as_of: date | None = None) -> dict | None:
    """Everything known about the case's claim as of the end of `as_of` (default: the day the claim arrived)."""
    with conn.transaction():
        row = conn.execute("SELECT deduction_id FROM investigation_case WHERE case_id = %s", (case_id,)).fetchone()
        if row is None:
            return None
        did = row[0] if isinstance(row, tuple) else row["deduction_id"]
        conn.execute("SET LOCAL ROLE cpgos_agent")
        cur = conn.cursor(row_factory=dict_row)
        c = cur.execute("""SELECT deduction_id, claim_number, partner_id, sku_id, store_id, amount, deduction_date,
                                  period_start, period_end, raw_invoice_ref
                           FROM observed.deduction WHERE deduction_id = %s""", (did,)).fetchone()
        arrived = c["deduction_date"]
        a = as_of or arrived
        lo = (c["period_start"] or arrived) - LOOKBACK
        sources: dict[str, dict] = {}

        def run(key: str, sql: str, params: tuple, known_col: str = "known_on") -> list[dict]:
            rows = conn.cursor(row_factory=dict_row).execute(sql, params).fetchall()
            known = [r[known_col] for r in rows if r.get(known_col) is not None]
            newest = max(known) if known else None
            sources[key] = {"key": key, "label": LABELS[key], "rule": RULES[key], "count": len(rows),
                            "newest": _iso(newest), "freshness_days": None if newest is None else (a - newest).days,
                            "rows": []}
            return rows

        have_item = c["sku_id"] is not None
        have_store = have_item and c["store_id"] is not None
        empty_note = {"pos": "the claim names no store and item", "prices": "the claim names no store and item"}

        if have_store:
            pos = run("pos", """SELECT week_start, units, week_start + %s AS known_on FROM observed.retailer_pos_week
                                WHERE store_id = %s AND sku_id = %s AND week_start >= %s AND week_start + %s <= %s
                                ORDER BY week_start""", (POS_KNOWN, c["store_id"], c["sku_id"], lo, POS_KNOWN, a))
            sources["pos"]["rows"] = [{"week": _iso(r["week_start"]), "units": None if r["units"] is None else float(r["units"]),
                                       "known_on": _iso(r["known_on"])} for r in pos]
            pr = run("prices", """SELECT obs_date, shelf_price, obs_date + %s AS known_on FROM sales_observation
                                  WHERE granularity = 'week' AND store_id = %s AND sku_id = %s AND obs_date >= %s
                                    AND obs_date + %s <= %s AND shelf_price IS NOT NULL ORDER BY obs_date""",
                     (POS_KNOWN, c["store_id"], c["sku_id"], lo, POS_KNOWN, a))
            sources["prices"]["rows"] = [{"week": _iso(r["obs_date"]), "price": _money(r["shelf_price"]),
                                          "known_on": _iso(r["known_on"])} for r in pr]
        else:
            for k in ("pos", "prices"):
                sources[k] = {"key": k, "label": LABELS[k], "rule": RULES[k], "count": 0, "newest": None,
                              "freshness_days": None, "rows": [], "note": empty_note[k]}

        if have_item:
            pm = run("promotions", """SELECT p.promotion_id, p.store_id, p.start_date, p.end_date, p.allowance_per_unit,
                                             p.start_date AS known_on
                                      FROM observed.promotion p JOIN observed.promotion_sku ps USING (promotion_id)
                                      WHERE p.partner_id = %s AND ps.sku_id = %s AND p.end_date >= %s
                                        AND p.start_date <= %s ORDER BY p.start_date, p.store_id""",
                     (c["partner_id"], c["sku_id"], lo, a))
            sources["promotions"]["rows"] = [{"promotion_id": r["promotion_id"], "store_id": r["store_id"],
                                              "start": _iso(r["start_date"]), "end": _iso(r["end_date"]),
                                              "allowance": _money(r["allowance_per_unit"]),
                                              "this_store": r["store_id"] == c["store_id"]} for r in pm]
        else:
            sources["promotions"] = {"key": "promotions", "label": LABELS["promotions"], "rule": RULES["promotions"],
                                     "count": 0, "newest": None, "freshness_days": None, "rows": [],
                                     "note": "the claim names no item"}

        inv = run("invoice", """SELECT invoice_id, invoice_number, invoice_date, total_amount, invoice_date AS known_on
                                FROM invoice WHERE partner_id = %s AND upper(invoice_number) = upper(%s)
                                  AND invoice_date <= %s""", (c["partner_id"], c["raw_invoice_ref"] or "", a))
        sources["invoice"]["rows"] = [{"invoice": r["invoice_number"], "date": _iso(r["invoice_date"]),
                                       "total": _money(r["total_amount"])} for r in inv]
        if not c["raw_invoice_ref"]:
            sources["invoice"]["note"] = "the claim names no invoice"
        ids = [r["invoice_id"] for r in inv]
        dl = run("delivery", """SELECT s.invoice_id, s.scheduled_date, s.delivered_date, s.delivered_date AS known_on,
                                       (SELECT sum(r.units_received) FROM invoice_line il
                                          JOIN observed.receipt_line r USING (invoice_line_id)
                                         WHERE il.invoice_id = s.invoice_id
                                           AND (%s::bigint IS NULL OR il.sku_id = %s)) AS units_received
                                FROM observed.shipment s WHERE s.invoice_id = ANY(%s) AND s.delivered_date <= %s""",
                 (c["sku_id"], c["sku_id"], ids, a))
        sources["delivery"]["rows"] = [{"scheduled": _iso(r["scheduled_date"]), "delivered": _iso(r["delivered_date"]),
                                        "units_received": None if r["units_received"] is None else float(r["units_received"])}
                                       for r in dl]

        earlier_where = """FROM observed.deduction WHERE partner_id = %s AND deduction_id <> %s AND deduction_date < %s
                             AND ((%s::bigint IS NOT NULL AND sku_id = %s)
                                  OR (%s <> '' AND upper(raw_invoice_ref) = upper(%s)))"""
        ep = (c["partner_id"], did, a, c["sku_id"], c["sku_id"], c["raw_invoice_ref"] or "", c["raw_invoice_ref"] or "")
        n_earlier, newest_e = conn.cursor(row_factory=tuple_row).execute(
            f"SELECT count(*), max(deduction_date) {earlier_where}", ep).fetchone()
        er = conn.cursor(row_factory=dict_row).execute(
            f"SELECT claim_number, deduction_date, amount {earlier_where} ORDER BY deduction_date DESC, claim_number LIMIT %s",
            ep + (EARLIER_SHOWN,)).fetchall()
        sources["earlier_claims"] = {"key": "earlier_claims", "label": LABELS["earlier_claims"], "rule": RULES["earlier_claims"],
                                     "count": n_earlier, "newest": _iso(newest_e),
                                     "freshness_days": None if newest_e is None else (a - newest_e).days,
                                     "rows": [{"claim": r["claim_number"], "date": _iso(r["deduction_date"]),
                                               "amount": _money(r["amount"])} for r in er]}

        tm = run("terms", "SELECT term_key, value, source FROM trade_term WHERE partner_id = %s ORDER BY term_key",
                 (c["partner_id"],))
        sources["terms"]["rows"] = [{"term": r["term_key"], "value": _money(r["value"]), "source": r["source"]} for r in tm]
    # Inside a caller's open transaction SET LOCAL outlives the block above; hand the caller back its own role.
    conn.execute("RESET ROLE")

    return {"case_id": case_id, "claim_number": c["claim_number"], "version": CONTEXT_VERSION,
            "as_of": a.isoformat(), "claim_arrived": arrived.isoformat(), "claim_received": arrived <= a,
            "sources": [sources[k] for k in LABELS]}
