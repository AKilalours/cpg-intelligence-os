"""Cash from a bank file, remittance from email (docs/decisions.md, "Cash from the bank, remittance from email").

Example: every payment in the test world is written as a BAI2 credit plus an emailed advice. They are loaded in a
mixed order (some emails before the bank file, some after), and cash application sees exactly the lines and
matches it saw before. Then each kind of bad input is planted once, and none of them becomes a payment.
"""

from __future__ import annotations

import hashlib
import re
from datetime import date
from decimal import Decimal

import pytest

from cpgos.ingest import bai2, cash_intake as ci, email_advice as ea
from tests.test_agent_investigate import _world
from tests.test_remittance_fixed import _empty_payments, _lines, _matches

DOMAIN = "kehe.com"


def test_the_documented_bank_file_and_email_parse():
    t = "\n".join(ln[4:].split("   ")[0].strip() for ln in bai2.__doc__.splitlines() if re.match(r"    \d\d,", ln))
    (c,) = bai2.parse(t)
    assert (c.amount, c.payment_reference, c.originator, c.bank_reference) == \
        (Decimal("8128.56"), "ACH00600039", "KeHE", "BR0001")
    raw = ea.write("remit@kehe.com", "ACH00600039",
                   [{"ref": "INV-104233", "code": None, "gross": Decimal("8153.56"), "deduction": Decimal("0"),
                     "net": Decimal("8153.56")},
                    {"ref": None, "code": "DM", "gross": None, "deduction": Decimal("25"), "net": Decimal("-25")}])
    a = ea.parse(raw)
    assert a.holds == [] and a.total == Decimal("8128.56") and [x["net"] for x in a.lines] == \
        [Decimal("8153.56"), Decimal("-25.00")]


def test_a_continued_record_and_its_line_counts():
    w = bai2.write([{"type_code": "115", "amount": Decimal("3"), "bank_reference": "B2", "payment_reference": "P2",
                     "originator": "Walmart (M5), Inc"}], date(2014, 6, 27))
    split = w.replace(",Walmart (M5), Inc\n", ",Walmart (M5),\n88, Inc\n")
    with pytest.raises(bai2.Rejected, match="record count"):        # trailers count lines, 88s included
        bai2.parse(split)
    fixed = re.sub(r"^(49,\d+),(\d+)/", lambda m: f"{m[1]},{int(m[2]) + 1}/", split, flags=re.M)
    fixed = re.sub(r"^(98,\d+,\d+),(\d+)/", lambda m: f"{m[1]},{int(m[2]) + 1}/", fixed, flags=re.M)
    fixed = re.sub(r"^(99,\d+,\d+),(\d+)/", lambda m: f"{m[1]},{int(m[2]) + 1}/", fixed, flags=re.M)
    (c,) = bai2.parse(fixed)
    assert c.originator == "Walmart (M5), Inc" and c.amount == Decimal("3.00")


def _source(conn):
    pays = conn.execute("""SELECT p.payment_id, p.payment_reference, p.amount, t.name, p.payment_date FROM payment p
                           JOIN trading_partner t USING (partner_id) ORDER BY p.payment_id""").fetchall()
    credits, emails = [], []
    for i, (pid, ref, amt, name, day) in enumerate(pays):
        credits.append({"type_code": "165", "amount": amt, "bank_reference": f"BR{i:06d}", "payment_reference": ref,
                        "originator": name, "value_date": day})
        lines = [{"ref": r, "code": c, "gross": g, "deduction": d, "net": n} for r, c, g, d, n in conn.execute(
            """SELECT raw_invoice_ref, raw_code, gross_amount, deduction_amount, net_amount FROM remittance_line
               WHERE payment_id = %s ORDER BY line_number""", (pid,))]
        emails.append((f"advice_{ref}.eml", lines, ref))
    names = {p[3] for p in pays}
    return credits, emails, names


@pytest.fixture
def world(conn):
    _world(conn)
    credits, emails, names = _source(conn)
    assert names == {"KeHE"}
    before_lines, before_matches = _lines(conn), _matches(conn)
    _empty_payments(conn)
    ci.register_sender_domain(conn, "KeHE", DOMAIN)
    return conn, credits, emails, before_lines, before_matches


def _mail(emails, **kw):
    return [(f, ea.write(f"remittance@{DOMAIN}", ref, lines, **kw)) for f, lines, ref in emails]


def test_bank_file_and_emails_in_any_order_give_cash_application_the_same_lines_and_matches(world):
    conn, credits, emails, before_lines, before_matches = world
    mails = _mail(emails)
    half = len(mails) // 2
    for f, raw in mails[:half]:                                  # advice that arrives before the money
        assert ci.load_email(conn, raw, f)["status"] == "waiting"
    out = ci.load_bank_file(conn, bai2.write(credits, date(2016, 3, 1)), "bank_20160301.bai")
    assert out["status"] == "loaded" and out["credits"] == len(credits) and out["paired"] == half
    for f, raw in mails[half:]:                                  # advice that arrives after the money
        assert ci.load_email(conn, raw, f)["paired"] == 1
    assert _lines(conn) == before_lines
    assert _matches(conn) == before_matches
    w = ci.waiting(conn)
    assert w["cash_waiting_for_advice"] == [] and w["advice_waiting_for_cash"] == [] and w["held"] == []
    assert ci.load_email(conn, mails[0][1], mails[0][0])["status"] == "already_loaded"
    assert ci.load_bank_file(conn, bai2.write(credits, date(2016, 3, 1)), "again.bai")["status"] == "already_loaded"
    assert (len(credits), len(before_lines), len(before_matches)) == (32, 113, 69)   # the whole test world


def test_a_bank_file_whose_control_total_is_off_keeps_nothing(world):
    conn, credits, *_ = world
    text = bai2.write(credits, date(2016, 3, 1))
    bad = re.sub(r"^99,(\d+),", lambda m: f"99,{int(m[1]) + 1},", text, flags=re.M)
    out = ci.load_bank_file(conn, bad, "bank_bad_total.bai")
    assert out["status"] == "rejected" and "file trailer" in out["reason"]
    assert conn.execute("SELECT count(*) FROM bank_credit").fetchone()[0] == 0
    assert ci.load_bank_file(conn, bad, "again.bai")["status"] == "previously_rejected"



def test_a_bank_file_resent_while_the_first_copy_is_still_loading_is_not_called_rejected(world):
    """Decision 150, 80 workers: a re-sent bank file arrived while its original was mid-load and was answered
    previously_rejected. A run still in progress is not a rejection."""
    conn, credits, *_ = world
    text = bai2.write(credits, date(2016, 3, 1))
    sha = hashlib.sha256(text.encode()).hexdigest()
    dv = conn.execute("""INSERT INTO dataset_version (dataset_key, file_name, sha256, license, data_origin)
                         VALUES (%s, 'first.bai', %s, 'bank activity file, BAI2 layout', 'real_anchored_generated')
                         RETURNING dataset_version_id""", (ci.DATASET_KEY, sha)).fetchone()[0]
    run = conn.execute("""INSERT INTO ingestion_run (dataset_version_id, contract_name, contract_version, code_version,
                                                     status, scope)
                          VALUES (%s, %s, %s, 'test', 'running', '{}') RETURNING run_id""",
                       (dv, bai2.CONTRACT, bai2.CONTRACT_VERSION)).fetchone()[0]   # another worker, mid-load
    assert ci.load_bank_file(conn, text, "again.bai")["status"] == "being_loaded"
    ci._finish(conn, run, "succeeded", len(credits), None)
    assert ci.load_bank_file(conn, text, "again.bai")["status"] == "already_loaded"


PLANTED = {
    "look-alike sender domain": dict(sender="remittance@kehe-remit.co"),
    "no DMARC pass": dict(dmarc=False),
    "asks to change bank details": dict(note="Please use our new bank account for this and future payments."),
    "line arithmetic wrong": dict(break_line=True),
    "total differs from the bank": dict(off_by=Decimal("0.01")),
}


def test_every_planted_fault_is_held_and_none_becomes_a_payment(world):
    conn, credits, emails, *_ = world
    planted = list(PLANTED.items())
    bad_refs = {}
    for (name, kw), (f, lines, ref) in zip(planted, emails):
        lines = [dict(x) for x in lines]
        if kw.get("break_line"):
            lines[0]["net"] += Decimal("1.00")
        sender = kw.get("sender", f"remittance@{DOMAIN}")
        raw = ea.write(sender, ref, lines, dmarc=kw.get("dmarc", True), note=kw.get("note", ""))
        if "off_by" in kw:
            raw = raw.replace(f"Total: {sum((x['net'] for x in lines), Decimal(0)):.2f}".encode(),
                              f"Total: {sum((x['net'] for x in lines), Decimal(0)) + kw['off_by']:.2f}".encode())
        bad_refs[ref] = name
        ci.load_email(conn, raw, f)
    unknown = dict(credits[len(planted)], originator="KEHE DISTRIBUTORS LLC")   # a payer name not on file
    ci.load_bank_file(conn, bai2.write(credits[:len(planted)] + [unknown], date(2016, 3, 1)), "bank.bai")
    paid = {r[0] for r in conn.execute("SELECT payment_reference FROM payment")}
    assert paid.isdisjoint(bad_refs) and unknown["payment_reference"] not in paid
    reasons = dict(conn.execute("SELECT payment_reference, hold_reasons FROM remittance_advice").fetchall())
    assert "not on file" in " ".join(reasons[next(r for r, n in bad_refs.items() if n.startswith("look"))])
    assert "DMARC" in " ".join(reasons[next(r for r, n in bad_refs.items() if n.startswith("no DMARC"))])
    assert "bank or payment details" in " ".join(reasons[next(r for r, n in bad_refs.items() if "bank" in n)])
    assert "minus deduction" in " ".join(reasons[next(r for r, n in bad_refs.items() if "arithmetic" in n)])
    total_ref = next(r for r, n in bad_refs.items() if n.startswith("total"))
    assert any("add up" in x or "bank credited" in x for x in reasons[total_ref])
    held_cash = dict(conn.execute("SELECT payment_reference, hold_reason FROM bank_credit WHERE status = 'held'"))
    assert "is not on file" in held_cash[unknown["payment_reference"]]
    assert len(ci.waiting(conn)["held"]) >= len(planted) + 1


def test_a_resent_advice_arriving_at_the_same_moment_is_already_loaded_not_an_error(db_url):
    """Decision 150, 80 workers: an advice and its re-send reached two workers at once; both passed the
    "already on file?" check and the second insert failed with UniqueViolation. It must say already_loaded."""
    import threading
    import time

    import psycopg

    with psycopg.connect(db_url, autocommit=True) as setup:
        setup.execute("INSERT INTO trading_partner (name, partner_type) VALUES ('Retailer 01', 'retailer')")
        ci.register_sender_domain(setup, "Retailer 01", "retailer01.example")
    raw = ea.write("remittance@retailer01.example", "R01-00121",
                   [{"ref": "INV-0100121", "code": None, "gross": Decimal("10.00"), "deduction": Decimal("0"),
                     "net": Decimal("10.00")}])
    first = psycopg.connect(db_url)                       # loads it, but has not committed yet
    second = psycopg.connect(db_url, autocommit=True)     # the re-send, a moment later
    watch = psycopg.connect(db_url, autocommit=True)
    try:
        assert ci.load_email(first, raw, "R01-00121.eml")["status"] == "waiting"
        out: dict = {}

        def resend():
            try:
                out["result"] = ci.load_email(second, raw, "R01-00121-again.eml")
            except Exception as e:  # what the 80-worker run saw
                out["error"] = e

        t = threading.Thread(target=resend)
        t.start()
        for _ in range(100):                              # until the re-send waits on the first one's insert
            if watch.execute("""SELECT count(*) FROM pg_stat_activity
                                WHERE datname = current_database() AND wait_event_type = 'Lock'""").fetchone()[0]:
                break
            time.sleep(0.05)
        else:
            pytest.fail("the re-send never reached the insert")
        first.commit()
        t.join(10)
        assert "error" not in out, out.get("error")
        assert out["result"]["status"] == "already_loaded"
        assert watch.execute("SELECT count(*) FROM remittance_advice").fetchone()[0] == 1
    finally:
        for c in (first, second, watch):
            c.close()
