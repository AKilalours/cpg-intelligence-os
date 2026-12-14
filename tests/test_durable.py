"""Durable, idempotent agent runs (docs/decisions.md 143): kill the run anywhere, resume, get the same records.

Example: a run killed at claim 7, after claim 7's writes but before its commit, leaves claims 0 to 6 done and nothing
of claim 7. Resumed, it does 7 onwards once. The calculation rows, cases and audit events then equal an
uninterrupted run's, row for row, with nothing written twice.
"""

from __future__ import annotations

import json
import signal
import subprocess
import sys
from pathlib import Path

import psycopg
import pytest

from cpgos.agent import durable
from cpgos.agent import investigate as inv
from tests.test_agent_investigate import _world

ROOT = Path(__file__).resolve().parents[1]


class Killed(Exception):
    """Stands in for the process dying at this point (the SIGKILL tests do it for real)."""


def ledger(conn) -> dict:
    """The agent's records without database ids or clock times."""
    calcs = sorted(conn.execute("""SELECT kind, formula_version, inputs::text, result::text FROM calculation
                                   WHERE computed_by = 'cpgos.agent.tools'""").fetchall())
    cases = sorted(conn.execute("SELECT deduction_id, status FROM investigation_case").fetchall())
    events = []
    for did, actor, action, payload, n_calc in conn.execute(
            """SELECT c.deduction_id, a.actor_type, a.action, a.payload, cardinality(a.calculation_ids)
               FROM audit_event a JOIN investigation_case c USING (case_id)"""):
        for call in payload.get("tool_calls", []):
            call.pop("calculation_id", None)                # an id, different on every run by design
        events.append((did, actor, action, json.dumps(payload, sort_keys=True), n_calc))
    return {"calculations": calcs, "cases": cases, "events": sorted(events)}


def reset(conn) -> None:
    """Back to before any agent run. Audit events and calculations are append-only (migrations 0003, 0007); only
    this throwaway test database lifts that, for this delete, and puts it straight back."""
    with conn.transaction():
        conn.execute("ALTER TABLE audit_event DISABLE TRIGGER audit_event_append_only")
        conn.execute("ALTER TABLE calculation DISABLE TRIGGER calculation_append_only")
        conn.execute("DELETE FROM agent_step")
        conn.execute("DELETE FROM agent_run")
        conn.execute("DELETE FROM audit_event WHERE case_id IS NOT NULL")
        conn.execute("DELETE FROM investigation_case")
        conn.execute("DELETE FROM calculation WHERE computed_by = 'cpgos.agent.tools'")
        conn.execute("ALTER TABLE audit_event ENABLE TRIGGER audit_event_append_only")
        conn.execute("ALTER TABLE calculation ENABLE TRIGGER calculation_append_only")


@pytest.fixture
def world(conn):
    _world(conn, damage={"p_claim_store_missing": 0.3}, p_promo_overclaim=0.5)
    ref_run = durable.run(conn, "reference")
    ref = ledger(conn)
    n = len(ref_run["findings"])
    assert n >= 10 and ref_run["ran"] == n and len(ref["cases"]) == n
    assert len({d for d, _ in ref["cases"]}) == n                         # one case per claim
    reset(conn)
    return conn, ref, n


def test_the_durable_run_records_what_the_old_two_step_save_did(world):
    conn, ref, _ = world
    inv.save(conn, inv.investigate(conn))
    assert ledger(conn) == ref


@pytest.mark.parametrize("moment", [durable.BEFORE_COMMIT, durable.AFTER_COMMIT])
def test_killed_at_every_step_and_resumed_the_records_are_identical(world, moment):
    conn, ref, n = world
    for k in range(n):
        def crash(step, m, k=k):
            if step == k and m == moment:
                raise Killed
        with pytest.raises(Killed):
            durable.run(conn, f"run-{k}", crash=crash)
        done = conn.execute("SELECT count(*) FROM agent_step WHERE finished_at IS NOT NULL").fetchone()[0]
        assert done == (k if moment == durable.BEFORE_COMMIT else k + 1)    # nothing half done survives
        again = durable.run(conn, f"run-{k}")
        assert again["ran"] + again["already_done"] == n and again["already_done"] == done
        assert ledger(conn) == ref, (k, moment)
        reset(conn)


@pytest.mark.parametrize("moment", [durable.BEFORE_COMMIT, durable.AFTER_COMMIT])
def test_a_real_sigkill_then_resume_gives_the_same_records(world, db_url, moment):
    conn, ref, n = world
    for k in sorted({0, n // 2, n - 1}):
        p = subprocess.run([sys.executable, "-m", "tests.durable_child", db_url, f"kill-{k}", str(k), moment],
                           cwd=ROOT, capture_output=True, text=True, timeout=300)
        assert p.returncode == -signal.SIGKILL, p.stderr[-2000:]
        durable.run(conn, f"kill-{k}")
        assert ledger(conn) == ref, (k, moment)
        reset(conn)


def test_the_same_run_twice_does_the_work_once(world):
    conn, ref, n = world
    first = durable.run(conn, "twice")
    second = durable.run(conn, "twice")
    assert first["ran"] == n and second["ran"] == 0 and second["already_done"] == n
    assert ledger(conn) == ref
    assert [f.action for f in first["findings"]] == [f.action for f in second["findings"]]


def test_a_second_process_on_the_same_step_is_refused_by_the_key(world, db_url):
    """Two workers race for step 0: the first holds the key uncommitted; the second waits, then is refused."""
    conn, _, _ = world
    run_id = conn.execute("""INSERT INTO agent_run (run_key, agent_version, params) VALUES ('race', %s, '{"deduction_ids": [1]}')
                             RETURNING run_id""", (inv.AGENT_VERSION,)).fetchone()[0]
    key = durable.idempotency_key("race", inv.AGENT_VERSION, 1)
    did = conn.execute("SELECT min(deduction_id) FROM deduction").fetchone()[0]
    with psycopg.connect(db_url) as a, psycopg.connect(db_url, autocommit=True) as b:
        a.execute("INSERT INTO agent_step (run_id, step_no, deduction_id, idempotency_key) VALUES (%s, 0, %s, %s)",
                  (run_id, did, key))
        b.execute("SET lock_timeout = '200ms'")
        with pytest.raises(psycopg.errors.LockNotAvailable):              # b waits on a's uncommitted key
            b.execute("INSERT INTO agent_step (run_id, step_no, deduction_id, idempotency_key) VALUES (%s, 1, %s, %s)",
                      (run_id, did, key))
        a.commit()
        with pytest.raises(psycopg.errors.UniqueViolation):               # and once a commits, b is refused
            b.execute("INSERT INTO agent_step (run_id, step_no, deduction_id, idempotency_key) VALUES (%s, 1, %s, %s)",
                      (run_id, did, key))


def test_resuming_with_a_different_agent_version_is_refused(world, monkeypatch):
    conn, _, _ = world
    conn.execute("""INSERT INTO agent_run (run_key, agent_version, params) VALUES ('old', 'investigator-0.9', '{"deduction_ids": []}')""")
    with pytest.raises(ValueError, match="started by investigator-0.9"):
        durable.run(conn, "old")


def test_the_old_two_step_path_writes_calculations_twice_after_a_crash(world):
    """Why this exists: investigate() committed its calculation rows, then save() wrote the cases. Killed in between
    and run again, every calculation row is written a second time, and they cannot be deleted (append-only)."""
    conn, ref, _ = world
    inv.investigate(conn)                                    # ... and the process dies here, before save()
    inv.save(conn, inv.investigate(conn))                    # the rerun
    got = ledger(conn)
    assert got["cases"] == ref["cases"] and len(got["calculations"]) == 2 * len(ref["calculations"]) > 0



# ---------- the audit export (docs/decisions.md 143) ----------

def test_a_case_exports_its_run_inputs_versions_checks_and_people(world):
    from cpgos.agent import audit, cases
    conn, _, _ = world
    durable.run(conn, "audited")
    case_id, did = conn.execute("""SELECT s.case_id, s.deduction_id FROM agent_step s
                                   WHERE s.result->>'action' = 'dispute' ORDER BY s.step_no LIMIT 1""").fetchone()
    cases.decide(conn, case_id, "approve", "A. Reviewer", "checked the arithmetic")
    e = audit.export(conn, case_id)
    assert e["produced_by"]["run_key"] == "audited"
    assert e["produced_by"]["idempotency_key"] == durable.idempotency_key("audited", inv.AGENT_VERSION, did)
    assert e["produced_by"]["agent_version"] == inv.AGENT_VERSION and e["recommendation"]["action"] == "dispute"
    assert e["inputs"] and all(i["tool"] and i["rows"] is not None for i in e["inputs"])
    assert e["calculations"] and e["checks"]["engine"] and e["checks"]["engine"][0]["engine_version"]
    people = e["human_decisions"]
    assert {p["reviewer"] for p in people} == {"A. Reviewer"} and {p["action"] for p in people} >= {"case_dispute"}
    assert all(t["at"] for t in e["timeline"]) and e["case"]["status"] == "closed"


def test_a_case_from_before_durable_runs_says_so_instead_of_inventing_a_run(world):
    from cpgos.agent import audit
    conn, _, _ = world
    inv.save(conn, inv.investigate(conn))
    case_id = conn.execute("SELECT min(case_id) FROM investigation_case").fetchone()[0]
    e = audit.export(conn, case_id)
    assert "before durable runs" in e["produced_by"]["note"] and e["produced_by"]["agent_version"] == inv.AGENT_VERSION
    assert "run_key" not in e["produced_by"]
