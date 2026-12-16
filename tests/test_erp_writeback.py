"""ERP write-back through a transactional outbox: every posted match reaches the ERP exactly once, even when
the ERP refuses calls, answers get lost after it committed, senders run at the same time, or a sender is
killed mid-call. A sender that simply retries is run under the same faults to show what goes wrong without it."""

import hashlib
import signal
import subprocess
import sys
import threading

import psycopg
import pytest

from cpgos.erp import sender
from cpgos.erp.standin import FaultyERP, StandinERP
from cpgos.erp.tieout import tieout
from cpgos.finance import cashapp
from cpgos.finance import review as fr
from cpgos.finance.world import build_world
from cpgos.ingest.reference import load_deduction_codes
from tests.test_finance_world import cfg, sales_fixture


@pytest.fixture
def world(conn):
    load_deduction_codes(conn)
    build_world(conn, sales_fixture(), cfg())
    cashapp.apply(conn, cashapp.match_all(conn, "full"))
    return conn


def _proposed(conn):
    return [r[0] for r in conn.execute("""SELECT remittance_line_id FROM cash_application
                                          WHERE status = 'proposed' ORDER BY remittance_line_id""").fetchall()]


def _post_and_reverse(conn, n_reverse=None):
    """Approve every suggested match, then reverse every third one, as reviewers would."""
    lines = _proposed(conn)
    assert len(lines) >= 20
    for rl in lines:
        fr.decide_cash(conn, rl, "approve", "akila")
    for rl in lines[::3][:n_reverse]:
        fr.reverse_cash(conn, rl, "akila", "customer says this paid another invoice")
    return lines


def _outbox(conn):
    return conn.execute("SELECT cash_application_id, kind, idempotency_key, status FROM erp_outbox "
                        "ORDER BY outbox_id").fetchall()


def test_approval_and_reversal_write_the_instruction_in_the_same_transaction(world):
    # The engine's own postings (lanes that earned autonomy) were instructed as they were written;
    # suggestions waiting for a person instruct nothing.
    auto = world.execute("SELECT count(*) FROM cash_application WHERE status = 'approved'").fetchone()[0]
    before = _outbox(world)
    assert len(before) == auto and {r[1] for r in before} <= {"apply"}
    rl = _proposed(world)[0]
    with world.transaction():                         # an approval that rolls back leaves no instruction
        fr.decide_cash(world, rl, "approve", "akila")
        raise psycopg.Rollback()
    assert _outbox(world) == before
    fr.decide_cash(world, rl, "approve", "akila")
    fr.decide_cash(world, _proposed(world)[0], "reject", "akila")    # a rejection instructs nothing
    fr.reverse_cash(world, rl, "akila", "wrong invoice")
    rows = _outbox(world)[len(before):]
    assert [r[1] for r in rows] == ["apply", "reverse"] and rows[0][0] == rows[1][0]
    for cid, kind, key, status in rows:
        assert key == hashlib.sha256(f"cpgos-erp-1|{kind}|{cid}".encode()).hexdigest() and status == "pending"
    payload = world.execute("SELECT payload FROM erp_outbox WHERE kind = 'reverse'").fetchone()[0]
    assert payload["reverses_external_ref"] == f"cpgos-ca-{rows[0][0]}"


def test_only_the_trigger_can_create_instructions(world):
    _post_and_reverse(world, n_reverse=1)
    for role in ("cpgos_engine", "cpgos_reviewer", "cpgos_erp_sender"):
        with pytest.raises(psycopg.errors.InsufficientPrivilege), world.transaction():
            world.execute(f"SET LOCAL ROLE {role}")
            world.execute("""INSERT INTO erp_outbox (cash_application_id, kind, idempotency_key, payload)
                             SELECT cash_application_id, 'reverse', repeat('0', 64), '{}' FROM cash_application
                             LIMIT 1""")
    with pytest.raises(psycopg.errors.InsufficientPrivilege), world.transaction():
        world.execute("SET LOCAL ROLE cpgos_erp_sender")    # the sender can mark delivery, never change the order
        world.execute("UPDATE erp_outbox SET payload = '{}'")
    with pytest.raises(psycopg.errors.InsufficientPrivilege), world.transaction():
        world.execute("SET LOCAL ROLE cpgos_reviewer")      # the ERP's ledger is not ours to touch
        world.execute("SELECT * FROM erp_standin.journal_entry")


def test_clean_delivery_ties_out(world, db_url):
    _post_and_reverse(world)
    erp = StandinERP(db_url)
    counts = sender.drain(world, erp)
    assert counts["retry"] == counts["conflict"] == 0
    report = tieout(world, erp.conn)
    assert report["ties_out"], report
    assert report["erp_entries"] == report["sent"] == len(_outbox(world))
    assert sender.drain(world, erp)["sent"] == 0           # a second run posts nothing


@pytest.mark.parametrize("dedupe", [False, True])
def test_refusals_and_lost_answers_never_double_post(world, db_url, dedupe):
    _post_and_reverse(world)
    erp = FaultyERP(StandinERP(db_url, dedupe=dedupe), seed=7, before=0.25, after=0.25, lookup_fail=0.1)
    counts = sender.drain(world, erp)
    assert erp.counts["after"] > 5 and erp.counts["before"] > 5        # the faults really happened
    if not dedupe:                                    # the README's ERP write-back row quotes exactly this run
        assert (len(_outbox(world)), erp.counts) == (76, {"before": 33, "after": 19, "lookup": 17})
    assert counts["found_existing"] >= erp.counts["after"] - counts["conflict"]
    report = tieout(world, erp.erp.conn)
    assert report["ties_out"], report


def test_a_sender_that_just_retries_double_posts_under_the_same_faults(world, db_url):
    _post_and_reverse(world)
    erp = FaultyERP(StandinERP(db_url), seed=7, before=0.25, after=0.25, lookup_fail=0.0)
    sender.naive_drain(world, erp)
    report = tieout(world, erp.erp.conn)
    # Every lost answer became one extra posting of the same cash.
    assert erp.counts["after"] == 22 and report["erp_entries"] - report["sent"] == 22   # quoted in the README
    assert not report["ties_out"] and report["duplicates"]


def test_concurrent_senders_and_killed_senders(world, db_url):
    _post_and_reverse(world)
    # Two senders die for real: one just before the ERP call, one just after the ERP committed.
    for moment in ("before_post", "after_post"):
        p = subprocess.run([sys.executable, "-m", "tests.erp_child", db_url, moment], capture_output=True, text=True, check=False)
        assert p.returncode == -signal.SIGKILL, p.stderr[-2000:]
    erp_ledger = StandinERP(db_url)
    first = world.execute("SELECT min(cash_application_id) FROM erp_outbox").fetchone()[0]
    assert len(erp_ledger.lookup(f"cpgos-ca-{first}")) == 1   # the dead sender's posting landed
    assert world.execute("SELECT count(*) FROM erp_outbox WHERE status = 'sent'").fetchone()[0] == 0

    errors = []

    def run(seed):
        try:
            with psycopg.connect(db_url, autocommit=True) as c:
                erp = FaultyERP(StandinERP(db_url), seed=seed, before=0.2, after=0.2, lookup_fail=0.05)
                sender.drain(c, erp)
                erp.erp.close()
        except Exception as e:                       # noqa: BLE001 - surfaced by the assert below
            errors.append(e)

    threads = [threading.Thread(target=run, args=(s,)) for s in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert errors == []
    sender.drain(world, StandinERP(db_url))          # anything a thread left for later
    report = tieout(world, erp_ledger.conn)
    assert report["ties_out"], report


def test_a_reference_already_used_for_different_values_is_held(world, db_url):
    _post_and_reverse(world, n_reverse=0)
    first = world.execute("SELECT payload FROM erp_outbox ORDER BY outbox_id LIMIT 1").fetchone()[0]
    erp = StandinERP(db_url)
    erp.post({**first, "amount": "1.00"})            # someone keyed this reference by hand, with another amount
    counts = sender.drain(world, erp)
    assert counts["conflict"] == 1
    status, err = world.execute("SELECT status, last_error FROM erp_outbox ORDER BY outbox_id LIMIT 1").fetchone()
    assert status == "conflict" and "different values" in err
    assert not tieout(world, erp.conn)["ties_out"]


def test_tieout_catches_a_missing_entry_and_an_orphan(world, db_url):
    _post_and_reverse(world, n_reverse=0)
    erp = StandinERP(db_url)
    sender.drain(world, erp)
    with psycopg.connect(db_url, autocommit=True) as admin:
        admin.execute("""DELETE FROM erp_standin.journal_entry
                         WHERE document_id = (SELECT min(document_id) FROM erp_standin.journal_entry)""")
    erp.post({"external_ref": "keyed-by-hand", "kind": "apply", "partner_id": 1, "invoice_number": "X1",
              "amount": "10.00"})
    report = tieout(world, erp.conn)
    assert len(report["missing"]) == 1 and report["orphans"] == ["keyed-by-hand"]
    assert len(report["invoice_net_mismatch"]) == 2 and not report["ties_out"]
