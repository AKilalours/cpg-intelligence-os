"""The true decisive record behind each claim, read with a privileged connection.

Read beside the answer key (eval.gt_deduction), like cpgos/agent/score.py: cpgos_agent can read neither
this module's queries (the undamaged `promotion`, `invoice`, `invoice_line` tables) nor eval.*, so this
is only ever run by the evaluator, never by the agent itself (docs/decisions.md 123).

No schema change was needed for this: `deduction.promotion_id`/`invoice_id` exist but the world
generator never populates them (checked: 0 of 312 non-null in a loaded world), so the decisive record
is derived the same way the generator decided validity in the first place, from the true store, SKU,
period, and invoice reference on the deduction row (never damaged; only the view `observed.deduction`
hides the store) joined against the records that were true when the claim was generated.
"""

from __future__ import annotations

import psycopg

from cpgos.finance.deductions import _kind

GOLD_VERSION = "evidence-gold-1.0.0"


def gold_records(conn: psycopg.Connection, deduction_ids: list[int] | None = None) -> dict[int, dict]:
    """{deduction_id: {"keys": {("promotion", id), ...} | {("invoice", id)}, "category": str}}.

    category: "promotion" or "invoice" (a single decisive record exists and is named in "keys"),
    "no_record" (the claim has no decisive record at all: a scan-back for a promotion that never
    existed, or an invoice reference with no invoice, same as the engine's own "not found" rule), or
    "out_of_scope" (spoils, or anything else with no single record that decides it; excluded from the
    hit-rate metric rather than folded into it, per docs/decisions.md 123).
    """
    rows = conn.execute(
        """SELECT d.deduction_id, d.partner_id, coalesce(c.code, '') AS code, coalesce(d.raw_reason, '') AS reason,
                  d.store_id, d.sku_id, d.period_start, d.period_end, d.raw_invoice_ref
           FROM deduction d LEFT JOIN deduction_code c USING (deduction_code_id)
           WHERE %(ids)s::bigint[] IS NULL OR d.deduction_id = ANY(%(ids)s)""",
        {"ids": deduction_ids}).fetchall()

    out: dict[int, dict] = {}
    for did, partner, code, reason, store, sku, p0, p1, inv_ref in rows:
        kind = _kind(code, reason)
        if kind == "scan_back":
            if not (store and sku and p0 and p1):
                out[did] = {"keys": set(), "category": "out_of_scope"}
                continue
            promos = conn.execute(
                """SELECT p.promotion_id FROM promotion p JOIN promotion_sku ps USING (promotion_id)
                   WHERE p.partner_id = %s AND p.store_id = %s AND ps.sku_id = %s
                     AND p.start_date <= %s AND p.end_date >= %s""",
                (partner, store, sku, p1, p0)).fetchall()
            keys = {("promotion", pid) for (pid,) in promos}
            out[did] = {"keys": keys, "category": "promotion" if keys else "no_record"}
        elif kind in ("shortage", "late_fee"):
            inv = conn.execute(
                "SELECT invoice_id FROM invoice WHERE partner_id = %s AND upper(invoice_number) = upper(%s)",
                (partner, inv_ref or "")).fetchone()
            out[did] = {"keys": {("invoice", inv[0])} if inv else set(), "category": "invoice" if inv else "no_record"}
        else:
            out[did] = {"keys": set(), "category": "out_of_scope"}
    return out
