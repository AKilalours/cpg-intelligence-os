"""Delivers the ERP outbox: each approved or reversed match is posted to the ERP exactly once.

Why it cannot double-post, in three parts:
1. The instruction is written by a trigger in the same transaction as the approval (migration erp_outbox),
   so an approval never exists without one, and a rolled-back approval leaves none behind.
2. A sender claims a row with FOR UPDATE SKIP LOCKED and keeps the lock until it records the outcome,
   so two senders never work on the same row at once.
3. Before posting, the sender always asks the ERP whether the entry is already there. A sender that died
   after the ERP committed but before we recorded it (or whose answer was lost) finds the entry on the next
   try and records it instead of posting again.

A reverse is only sent after its apply is recorded as sent: the ERP needs the original document.
"""

from __future__ import annotations

from decimal import Decimal

import psycopg
from psycopg.types.json import Jsonb

from cpgos.erp.standin import ERPError

CLAIM = """
SELECT o.outbox_id, o.kind, o.payload
FROM erp_outbox o
WHERE o.status = 'pending'
  AND (o.kind = 'apply' OR EXISTS (SELECT 1 FROM erp_outbox a
                                   WHERE a.cash_application_id = o.cash_application_id
                                     AND a.kind = 'apply' AND a.status = 'sent'))
ORDER BY o.outbox_id
LIMIT 1
FOR UPDATE OF o SKIP LOCKED
"""


def _same(entry, payload: dict) -> bool:
    return (entry.kind == payload["kind"] and entry.invoice_number == payload["invoice_number"]
            and entry.partner_id == payload["partner_id"] and entry.amount == Decimal(payload["amount"]))


def send_one(conn: psycopg.Connection, erp, crash=lambda moment: None) -> dict | None:
    """Deliver the oldest deliverable instruction. Returns what happened, or None when nothing is waiting."""
    with conn.transaction():
        conn.execute("SET LOCAL ROLE cpgos_erp_sender")
        row = conn.execute(CLAIM).fetchone()
        if row is None:
            return None
        outbox_id, kind, payload = row
        result = {"outbox_id": outbox_id, "kind": kind}
        try:
            found = erp.lookup(payload["external_ref"])
            if len(found) > 1 or (found and not _same(found[0], payload)):
                note = (f"{len(found)} entries already carry this reference" if len(found) > 1
                        else f"{found[0].document_id} carries this reference with different values")
                conn.execute("""UPDATE erp_outbox SET status = 'conflict', attempts = attempts + 1, last_error = %s
                                WHERE outbox_id = %s""", (note, outbox_id))
                result.update(status="conflict", error=note)
            else:
                doc = found[0].document_id if found else None
                result["found_existing"] = bool(found)
                if doc is None:
                    crash("before_post")
                    doc = erp.post(payload)
                    crash("after_post")
                conn.execute("""UPDATE erp_outbox SET status = 'sent', attempts = attempts + 1, last_error = NULL,
                                       erp_document_id = %s, sent_at = clock_timestamp()
                                WHERE outbox_id = %s""", (doc, outbox_id))
                conn.execute("""INSERT INTO audit_event (actor_type, actor_id, action, payload)
                                VALUES ('system', 'erp-sender', %s, %s)""",
                             (f"erp_{kind}_sent", Jsonb({"outbox_id": outbox_id, "erp_document_id": doc,
                                                         "external_ref": payload["external_ref"],
                                                         "found_existing": bool(found)})))
                result.update(status="sent", erp_document_id=doc)
        except ERPError as e:
            conn.execute("""UPDATE erp_outbox SET attempts = attempts + 1, last_error = %s WHERE outbox_id = %s""",
                         (f"{type(e).__name__}: {e}", outbox_id))
            result.update(status="retry", error=str(e))
        return result


def drain(conn: psycopg.Connection, erp, max_calls: int = 100_000) -> dict:
    """Send until nothing deliverable is left. Failed attempts are retried on the next pass."""
    counts = {"sent": 0, "retry": 0, "conflict": 0, "found_existing": 0}
    for _ in range(max_calls):
        r = send_one(conn, erp)
        if r is None:
            break
        counts[r["status"]] += 1
        counts["found_existing"] += int(r.get("found_existing", False))
    return counts


def naive_drain(conn: psycopg.Connection, erp, max_calls: int = 100_000) -> dict:
    """The counterfactual: post first, never look, retry on any error. Used only to show what goes wrong."""
    counts = {"sent": 0, "retry": 0}
    for _ in range(max_calls):
        with conn.transaction():
            conn.execute("SET LOCAL ROLE cpgos_erp_sender")
            row = conn.execute(CLAIM).fetchone()
            if row is None:
                break
            outbox_id, _, payload = row
            try:
                doc = erp.post(payload)
                conn.execute("""UPDATE erp_outbox SET status = 'sent', attempts = attempts + 1,
                                       erp_document_id = %s, sent_at = clock_timestamp() WHERE outbox_id = %s""",
                             (doc, outbox_id))
                counts["sent"] += 1
            except ERPError as e:
                conn.execute("UPDATE erp_outbox SET attempts = attempts + 1, last_error = %s WHERE outbox_id = %s",
                             (str(e), outbox_id))
                counts["retry"] += 1
    return counts
