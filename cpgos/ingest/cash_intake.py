"""Cash from the bank, remittance from email: each waits for the other, and only a matched pair becomes a payment
(docs/decisions.md, "Cash from the bank, remittance from email").

Analogy: a mailroom that holds an envelope until the matching deposit slip shows up. The bank file says money came
in (who, how much, the payer's reference); the email says what it was for. They arrive in any order, days apart.
Until both are here and agree on the payer, the reference and the amount to the cent, nothing reaches cash
application. When they disagree, both are held for a person with the reason. The payment and its lines land in the
same tables the other remittance layouts use, so cash application does not change.
"""

from __future__ import annotations

import hashlib
from decimal import Decimal

import psycopg
from psycopg.types.json import Jsonb

from cpgos import db
from cpgos.ingest import bai2, email_advice

DATASET_KEY = "bai2"


def register_sender_domain(conn: psycopg.Connection, partner_name: str, domain: str) -> None:
    """A person on our side records which email domain a partner really sends from (not read from any email)."""
    pid = conn.execute("SELECT partner_id FROM trading_partner WHERE name = %s", (partner_name,)).fetchone()
    if pid is None:
        raise ValueError(f"unknown partner {partner_name!r}")
    conn.execute("""INSERT INTO partner_external_id (partner_id, source_system, external_id, resolution_method,
                                                      confidence)
                    VALUES (%s, 'email_domain', %s, 'human', 1) ON CONFLICT (source_system, external_id) DO NOTHING""",
                 (pid[0], domain.lower()))


def _partner_by_domain(conn, domain: str) -> int | None:
    r = conn.execute("""SELECT partner_id FROM partner_external_id
                        WHERE source_system = 'email_domain' AND external_id = %s""", (domain,)).fetchone()
    return r[0] if r else None


def _partner_by_originator(conn, name: str) -> int | None:
    r = conn.execute("SELECT partner_id FROM trading_partner WHERE name = %s", (name,)).fetchone() or \
        conn.execute("""SELECT partner_id FROM partner_external_id
                        WHERE source_system = 'bank_originator' AND external_id = %s""", (name,)).fetchone()
    return r[0] if r else None


def load_bank_file(conn: psycopg.Connection, text: str, file_name: str,
                   origin: str = "real_anchored_generated") -> dict:
    """Validate a BAI2 file and keep its credits; a rejected file keeps nothing. Then pair what can be paired."""
    sha = hashlib.sha256(text.encode()).hexdigest()
    with conn.transaction():
        dv = conn.execute("""INSERT INTO dataset_version (dataset_key, file_name, sha256, license, data_origin)
                             VALUES (%s, %s, %s, 'bank activity file, BAI2 layout', %s)
                             ON CONFLICT (dataset_key, sha256) DO NOTHING RETURNING dataset_version_id""",
                          (DATASET_KEY, file_name, sha, origin)).fetchone()
        if dv is None:
            prior = conn.execute("""SELECT r.status FROM ingestion_run r JOIN dataset_version v USING (dataset_version_id)
                                    WHERE v.dataset_key = %s AND v.sha256 = %s ORDER BY r.run_id DESC LIMIT 1""",
                                 (DATASET_KEY, sha)).fetchone()
            # A copy still loading in another worker is not a rejection (decision 150, 80 workers).
            status = {"succeeded": "already_loaded", "running": "being_loaded"}.get(prior[0] if prior else "",
                                                                                   "previously_rejected")
            return {"status": status, "credits": 0}
        dv = dv[0]
        run = conn.execute("""INSERT INTO ingestion_run (dataset_version_id, contract_name, contract_version,
                                                         code_version, status, scope)
                              VALUES (%s, %s, %s, %s, 'running', %s) RETURNING run_id""",
                           (dv, bai2.CONTRACT, bai2.CONTRACT_VERSION, db.code_version(),
                            Jsonb({"file": file_name}))).fetchone()[0]
    try:
        credits = bai2.parse(text)
    except bai2.Rejected as e:
        _finish(conn, run, "rejected", 0, str(e))
        return {"status": "rejected", "reason": str(e), "run_id": run, "credits": 0}
    kept = held = 0
    with conn.transaction():
        for c in credits:
            pid = _partner_by_originator(conn, c.originator)
            r = conn.execute("""INSERT INTO bank_credit (dataset_version_id, bank_reference, type_code, originator,
                                    partner_id, payment_reference, value_date, currency, amount, status, hold_reason)
                                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                                ON CONFLICT (bank_reference) DO NOTHING RETURNING bank_credit_id""",
                             (dv, c.bank_reference, c.type_code, c.originator, pid, c.payment_reference,
                              c.value_date, c.currency, c.amount, "waiting" if pid else "held",
                              None if pid else f"payer {c.originator!r} is not on file")).fetchone()
            kept += r is not None
            held += r is not None and pid is None
    _finish(conn, run, "succeeded", kept, None)
    return {"status": "loaded", "run_id": run, "credits": kept, "held": held, **pair(conn)}


def load_email(conn: psycopg.Connection, raw: bytes, file_name: str) -> dict:
    """Read one emailed advice once; keep it waiting, or held with its reasons. Then pair what can be paired."""
    sha = hashlib.sha256(raw).hexdigest()
    if conn.execute("SELECT 1 FROM remittance_advice WHERE sha256 = %s", (sha,)).fetchone():
        return {"status": "already_loaded"}
    a = email_advice.parse(raw)
    pid = _partner_by_domain(conn, a.domain) if a.domain else None
    holds = list(a.holds)
    if pid is None:
        holds.append(f"sender domain {a.domain!r} is not on file for any trading partner")
    lines = [{k: (str(v) if isinstance(v, Decimal) else v) for k, v in x.items()} for x in a.lines]
    with conn.transaction():
        # Insert-if-absent in one step: the check above is only a shortcut. A re-send that arrives at the same
        # moment passes it too, and must then come back already_loaded, not as an error (decision 150, 80 workers).
        new = conn.execute("""INSERT INTO remittance_advice (sha256, file_name, sender, partner_id, payment_reference,
                                  stated_total, lines, status, hold_reasons)
                              VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                              ON CONFLICT (sha256) DO NOTHING RETURNING remittance_advice_id""",
                           (sha, file_name, a.sender, pid, a.payment_reference, a.total, Jsonb(lines),
                            "held" if holds else "waiting", Jsonb(holds))).fetchone()
    if new is None:
        return {"status": "already_loaded"}
    return {"status": "held" if holds else "waiting", "reasons": holds, **pair(conn)}


def pair(conn: psycopg.Connection) -> dict:
    """Every waiting advice with a waiting credit from the same payer and reference: equal amounts become a payment
    with its lines; different amounts hold both for a person."""
    paid = mismatched = 0
    with conn.transaction():
        rows = conn.execute(
            """SELECT a.remittance_advice_id, a.stated_total, a.lines, c.bank_credit_id, c.amount, c.partner_id,
                      c.payment_reference, c.value_date, c.currency, c.dataset_version_id
               FROM remittance_advice a JOIN bank_credit c
                 ON c.partner_id = a.partner_id AND c.payment_reference = a.payment_reference
               WHERE a.status = 'waiting' AND c.status = 'waiting'
               ORDER BY c.bank_credit_id FOR UPDATE OF a, c""").fetchall()
        used_a: set[int] = set()
        used_c: set[int] = set()
        for aid, total, lines, cid, amount, partner, ref, day, cur, dv in rows:
            if aid in used_a or cid in used_c:
                continue
            used_a.add(aid)
            used_c.add(cid)
            if Decimal(total) != Decimal(amount):
                why = f"the advice says {total}, the bank credited {amount}"
                conn.execute("UPDATE bank_credit SET status = 'held', hold_reason = %s WHERE bank_credit_id = %s",
                             (why, cid))
                conn.execute("""UPDATE remittance_advice SET status = 'held', hold_reasons = hold_reasons || %s
                                WHERE remittance_advice_id = %s""", (Jsonb([why]), aid))
                mismatched += 1
                continue
            p = conn.execute("""INSERT INTO payment (partner_id, payment_reference, payment_date, currency, amount,
                                                     dataset_version_id)
                                VALUES (%s, %s, %s, %s, %s, %s) ON CONFLICT (partner_id, payment_reference) DO NOTHING
                                RETURNING payment_id""", (partner, ref, day, cur, amount, dv)).fetchone()
            if p is None:
                why = "a payment with this reference is already on file"
                conn.execute("UPDATE bank_credit SET status = 'held', hold_reason = %s WHERE bank_credit_id = %s",
                             (why, cid))
                conn.execute("""UPDATE remittance_advice SET status = 'held', hold_reasons = hold_reasons || %s
                                WHERE remittance_advice_id = %s""", (Jsonb([why]), aid))
                mismatched += 1
                continue
            for x in lines:
                conn.execute("""INSERT INTO remittance_line (payment_id, line_number, raw_invoice_ref, raw_code,
                                                             gross_amount, deduction_amount, net_amount)
                                VALUES (%s, %s, %s, %s, %s, %s, %s)""",
                             (p[0], x["line"], x["ref"], x["code"], _d(x["gross"]), _d(x["deduction"]), _d(x["net"])))
            conn.execute("UPDATE bank_credit SET status = 'applied', payment_id = %s WHERE bank_credit_id = %s",
                         (p[0], cid))
            conn.execute("UPDATE remittance_advice SET status = 'applied', payment_id = %s WHERE remittance_advice_id = %s",
                         (p[0], aid))
            paid += 1
    return {"paired": paid, "held_on_pairing": mismatched}


def waiting(conn: psycopg.Connection) -> dict:
    """What a person sees: cash with no advice yet, advice with no cash yet, and everything held, with reasons."""
    return {
        "cash_waiting_for_advice": conn.execute(
            """SELECT bank_reference, originator, payment_reference, value_date, amount FROM bank_credit
               WHERE status = 'waiting' ORDER BY value_date, bank_reference""").fetchall(),
        "advice_waiting_for_cash": conn.execute(
            """SELECT file_name, sender, payment_reference, stated_total FROM remittance_advice
               WHERE status = 'waiting' ORDER BY received_at""").fetchall(),
        "held": conn.execute(
            """SELECT 'bank' AS source, bank_reference AS item, to_jsonb(ARRAY[hold_reason]) AS reasons
               FROM bank_credit WHERE status = 'held'
               UNION ALL SELECT 'email', file_name, hold_reasons FROM remittance_advice WHERE status = 'held'
               ORDER BY 1, 2""").fetchall()}


def _d(v) -> Decimal | None:
    return None if v is None else Decimal(v)


def _finish(conn, run, status, loaded, reason) -> None:
    with conn.transaction():
        conn.execute("""UPDATE ingestion_run SET status = %s, rows_in = %s, rows_loaded = %s, rows_quarantined = 0,
                               failure_reason = %s, finished_at = now() WHERE run_id = %s""",
                     (status, loaded, loaded, reason, run))
