"""A second remittance layout, onboarded end to end (docs/decisions.md 142, docs/onboarding_walkthrough.md).

Example: a payment written as fixed-width text loads back to the same remittance lines, and cash application
matches them to the same invoices as before. A line with wrong arithmetic is set aside; a trailer that does not
add up refuses the whole file.
"""

from __future__ import annotations

import re
from decimal import Decimal

import pytest

from cpgos.finance import cashapp
from cpgos.ingest import remittance_fixed as rf
from tests.test_agent_investigate import _world

def test_amounts_are_signed_cents_and_the_documented_example_parses():
    assert rf.cents(Decimal("8128.56")) == "+000000812856" and rf.amount("+000000812856") == Decimal("8128.56")
    assert rf.cents(Decimal("-25")) == "-000000002500" and rf.amount(rf.cents(None)) is None
    text = "\n".join(line[4:] for line in rf.__doc__.splitlines() if re.match(r"    [HDT]", line))
    (b,) = rf.parse(text)
    assert b.header["reference"] == "ACH00600039" and b.header["amount"] == Decimal("8128.56")
    assert [d["net"] for d in b.lines] == [Decimal("8153.56"), Decimal("-25.00")] and b.bad == []


def _lines(conn):
    return conn.execute("""SELECT p.payment_reference, r.line_number, r.raw_invoice_ref, r.raw_code, r.gross_amount,
                                  r.deduction_amount, r.net_amount
                           FROM remittance_line r JOIN payment p USING (payment_id) ORDER BY 1, 2""").fetchall()


def _matches(conn):
    key = dict(((r[0]), (r[1], r[2])) for r in conn.execute(
        "SELECT r.remittance_line_id, p.payment_reference, r.line_number FROM remittance_line r JOIN payment p USING (payment_id)"))
    inv = dict(conn.execute("SELECT invoice_id, invoice_number FROM invoice").fetchall())
    return sorted((key[m.remittance_line_id], inv.get(m.invoice_id), m.method, m.decision, round(m.confidence, 4))
                  for m in cashapp.match_all(conn, "full", replay=True))


@pytest.fixture
def world(conn):
    _world(conn)
    ids = [r[0] for r in conn.execute("SELECT payment_id FROM payment ORDER BY payment_id")]
    return conn, rf.write(conn, ids), _lines(conn), _matches(conn)


def _empty_payments(conn):
    conn.execute("TRUNCATE payment CASCADE")             # every payment and what hangs off it; invoices stay


def test_a_file_in_the_new_layout_loads_back_to_the_same_lines_and_matches_the_same_invoices(world):
    conn, text, before_lines, before_matches = world
    _empty_payments(conn)
    out = rf.load(conn, text, "kehe_fixed.txt")
    assert out["status"] == "loaded" and out["quarantined"] == 0 and out["lines"] == len(before_lines)
    assert _lines(conn) == before_lines
    assert _matches(conn) == before_matches                # cash application, unchanged, sees the same thing
    run = conn.execute("SELECT status, contract_name, rows_loaded FROM ingestion_run WHERE run_id = %s",
                       (out["run_id"],)).fetchone()
    assert run == ("succeeded", "remittance_fixed", len(before_lines))
    assert rf.load(conn, text, "kehe_fixed.txt")["status"] == "already_loaded"     # same bytes, not loaded twice


def test_a_line_with_wrong_arithmetic_is_quarantined_and_the_rest_loads(world):
    conn, text, before_lines, _ = world
    rows = text.splitlines()
    i = next(n for n, r in enumerate(rows) if r.startswith("D") and r[31] == "+")    # a cash line: break its gross
    rows[i] = rows[i][:31] + "+999999999999" + rows[i][44:]
    _empty_payments(conn)
    out = rf.load(conn, "\n".join(rows) + "\n", "kehe_fixed_bad_line.txt")
    assert out["status"] == "loaded" and out["quarantined"] == 1 and out["lines"] == len(before_lines) - 1
    (v,) = conn.execute("SELECT violations FROM quarantined_row WHERE run_id = %s", (out["run_id"],)).fetchone()
    assert "is not gross" in v[0]


def test_a_trailer_that_does_not_add_up_rejects_the_whole_file(world):
    conn, text, _, _ = world
    rows = text.splitlines()
    i = next(n for n, r in enumerate(rows) if r.startswith("T"))
    rows[i] = rows[i][:7] + rf.cents(rf.amount(rows[i][7:20]) + Decimal("0.01"))
    _empty_payments(conn)
    out = rf.load(conn, "\n".join(rows) + "\n", "kehe_fixed_bad_total.txt")
    assert out["status"] == "rejected" and "does not equal" in out["reason"]
    assert conn.execute("SELECT count(*) FROM payment").fetchone()[0] == 0              # nothing loaded
    assert conn.execute("SELECT status FROM ingestion_run WHERE run_id = %s", (out["run_id"],)).fetchone()[0] == "rejected"
    assert rf.load(conn, "\n".join(rows) + "\n", "again.txt")["status"] == "previously_rejected"


def test_an_unknown_partner_rejects_the_file(world):
    conn, text, _, _ = world
    _empty_payments(conn)
    out = rf.load(conn, text.replace("HKeHE ", "HKeHF ", 1), "unknown.txt")
    assert out["status"] == "rejected" and "unknown partner" in out["reason"]


def test_a_file_resent_while_its_first_copy_is_still_loading_is_not_called_rejected(world):
    """Same root cause as the bank-file loader (decision 150, 80 workers): any earlier run that had not succeeded,
    including one still running in another worker, was answered previously_rejected."""
    import hashlib

    conn, text, _, _ = world
    _empty_payments(conn)
    sha = hashlib.sha256(text.encode()).hexdigest()
    dv = conn.execute("""INSERT INTO dataset_version (dataset_key, file_name, sha256, license, data_origin)
                         VALUES (%s, 'first.txt', %s, 'simulated remittance in a fixed-width layout',
                                 'real_anchored_generated') RETURNING dataset_version_id""",
                      (rf.DATASET_KEY, sha)).fetchone()[0]
    run = conn.execute("""INSERT INTO ingestion_run (dataset_version_id, contract_name, contract_version, code_version,
                                                     status, scope)
                          VALUES (%s, %s, %s, 'test', 'running', '{}') RETURNING run_id""",
                       (dv, rf.CONTRACT, rf.CONTRACT_VERSION)).fetchone()[0]          # another worker, mid-load
    assert rf.load(conn, text, "again.txt")["status"] == "being_loaded"
    conn.execute("UPDATE ingestion_run SET status = 'succeeded', finished_at = now() WHERE run_id = %s", (run,))
    assert rf.load(conn, text, "again.txt")["status"] == "already_loaded"
