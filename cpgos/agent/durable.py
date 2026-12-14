"""Durable, idempotent agent runs (docs/decisions.md 143).

Example: a run over 312 claims is killed while working on claim 140. Claims 1 to 139 are committed, each with its
case, audit event and calculation rows; claim 140's half-done work was never committed, so nothing of it exists.
Starting the run again under the same key skips 1 to 139 and carries on from 140. The records end up exactly as if
the run had never been interrupted: no claim investigated twice, no calculation row written twice.

Why one transaction per claim: before this, `investigate()` wrote every calculation row and then `save()` wrote the
cases in a second transaction, so a crash between them left orphan calculation rows and a rerun wrote them again.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from dataclasses import asdict
from decimal import Decimal

import psycopg
from psycopg.errors import UniqueViolation
from psycopg.types.json import Jsonb

from cpgos.agent import investigate as inv
from cpgos.agent.retrieval import Retriever
from cpgos.agent.tools import Tools

BEFORE_COMMIT, AFTER_COMMIT = "before_commit", "after_commit"


def idempotency_key(run_key: str, agent_version: str, deduction_id: int) -> str:
    return hashlib.sha256(f"{run_key}|{agent_version}|{deduction_id}".encode()).hexdigest()


def _finding(d: dict) -> inv.Finding:
    return inv.Finding(**{**d, "recoverable": Decimal(d["recoverable"])})


def run(conn: psycopg.Connection, run_key: str, deduction_ids: list[int] | None = None,
        retriever: Retriever | None = None, crash: Callable[[int, str], None] | None = None) -> dict:
    """Run (or resume) the investigator over claims, one committed step per claim.

    `conn` must be in autocommit mode: each step is its own transaction. `crash(step_no, moment)` is a test hook
    called after a step's writes but before its commit, and again just after the commit.
    Returns the run id, how many steps ran now and how many were already done, and every step's finding in order.
    """
    if not conn.autocommit:
        raise ValueError("durable runs manage their own transactions: pass an autocommit connection")
    if deduction_ids is None:
        deduction_ids = [r[0] for r in conn.execute(
            """SELECT DISTINCT d.deduction_id FROM observed.deduction d JOIN deduction_assessment a USING (deduction_id)
               ORDER BY 1""")]
    row = conn.execute("""INSERT INTO agent_run (run_key, agent_version, params) VALUES (%s, %s, %s)
                          ON CONFLICT (run_key) DO NOTHING RETURNING run_id""",
                       (run_key, inv.AGENT_VERSION, Jsonb({"deduction_ids": deduction_ids}))).fetchone()
    if row is None:                                     # resuming: the same run, the same claims, the same agent
        run_id, version, params = conn.execute(
            "SELECT run_id, agent_version, params FROM agent_run WHERE run_key = %s", (run_key,)).fetchone()
        if version != inv.AGENT_VERSION:
            raise ValueError(f"run {run_key!r} was started by {version}; this is {inv.AGENT_VERSION}")
        deduction_ids = params["deduction_ids"]
    else:
        run_id = row[0]
    done = {r[0] for r in conn.execute("SELECT step_no FROM agent_step WHERE run_id = %s AND finished_at IS NOT NULL",
                                       (run_id,))}
    ran = skipped = 0
    for step_no, did in enumerate(deduction_ids):
        if step_no in done:
            skipped += 1
            continue
        try:
            with conn.transaction():
                # Claim the key first: a second process on the same step blocks here until this one ends.
                step_id = conn.execute("""INSERT INTO agent_step (run_id, step_no, deduction_id, idempotency_key)
                                          VALUES (%s, %s, %s, %s) RETURNING step_id""",
                                       (run_id, step_no, did, idempotency_key(run_key, inv.AGENT_VERSION, did))
                                       ).fetchone()[0]
                conn.execute("SET LOCAL ROLE cpgos_agent")
                t = Tools(conn)
                f = inv._one(t, did, retriever)
                f.tool_calls = t.log
                case_id = inv.save_one(conn, f)
                conn.execute("RESET ROLE")
                conn.execute("UPDATE agent_step SET case_id = %s, result = %s, finished_at = now() WHERE step_id = %s",
                             (case_id, Jsonb(json.loads(json.dumps(asdict(f), default=str))), step_id))
                if crash:
                    crash(step_no, BEFORE_COMMIT)
        except UniqueViolation:                         # another process finished this step first
            skipped += 1
            continue
        ran += 1
        if crash:
            crash(step_no, AFTER_COMMIT)
    conn.execute("UPDATE agent_run SET status = 'finished', finished_at = now() WHERE run_id = %s AND status = 'running'",
                 (run_id,))
    results = conn.execute("SELECT result FROM agent_step WHERE run_id = %s ORDER BY step_no", (run_id,)).fetchall()
    return {"run_id": run_id, "ran": ran, "already_done": skipped, "findings": [_finding(r[0]) for r in results]}
