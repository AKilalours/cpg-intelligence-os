"""Do our books and the ERP agree? Every posted match should appear in the ERP exactly once, with the same
amount, and every invoice should net to the same applied cash on both sides."""

from __future__ import annotations

from collections import Counter, defaultdict
from decimal import Decimal

import psycopg


def tieout(ours: psycopg.Connection, erp_conn: psycopg.Connection) -> dict:
    sent = ours.execute("""SELECT o.payload->>'external_ref', o.kind, (o.payload->>'amount')::numeric,
                                  o.payload->>'invoice_number', (o.payload->>'partner_id')::bigint
                           FROM erp_outbox o WHERE o.status = 'sent'""").fetchall()
    pending = ours.execute("SELECT count(*) FROM erp_outbox WHERE status <> 'sent'").fetchone()[0]
    ledger = erp_conn.execute("""SELECT external_ref, kind, amount, invoice_number, partner_id
                                 FROM erp_standin.journal_entry""").fetchall()
    per_ref = Counter(r[0] for r in ledger)
    amount = {r[0]: r[2] for r in ledger}
    expected = {r[0] for r in sent}
    report = {
        "sent": len(sent),
        "not_yet_sent": pending,
        "erp_entries": len(ledger),
        "duplicates": sorted(ref for ref, n in per_ref.items() if n > 1),
        "missing": sorted(r[0] for r in sent if per_ref[r[0]] == 0),
        "orphans": sorted(ref for ref in per_ref if ref not in expected),
        "amount_mismatch": sorted(r[0] for r in sent if r[0] in amount and amount[r[0]] != r[2]),
    }
    if pending == 0:
        # Net cash per invoice: ours from the matches themselves, the ERP's from its journal.
        ours_net = defaultdict(Decimal)
        for partner, inv, amt in ours.execute(
                """SELECT i.partner_id, i.invoice_number, c.applied_amount FROM cash_application c
                   JOIN invoice i USING (invoice_id) WHERE c.status = 'approved'""").fetchall():
            ours_net[(partner, inv)] += amt
        erp_net = defaultdict(Decimal)
        for _, kind, amt, inv, partner in ledger:
            erp_net[(partner, inv)] += amt if kind == "apply" else -amt
        keys = {k for k in set(ours_net) | set(erp_net) if ours_net[k] != erp_net[k]}
        report["invoice_net_mismatch"] = sorted(f"{p}:{i}" for p, i in keys)
    report["ties_out"] = (pending == 0 and not any(report[k] for k in
                          ("duplicates", "missing", "orphans", "amount_mismatch", "invoice_net_mismatch")))
    return report
