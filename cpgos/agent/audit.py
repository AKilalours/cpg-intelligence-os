"""The audit export for one case (docs/decisions.md 143): everything needed to re-check how it was decided.

Example, case 903 (claim R-0001117): the run and step that produced it with the step's idempotency key; every
record the agent read (tool, parameters, rows returned); the agent version; the calculation behind the $118.03 asked
back; the engine's assessment; the dispute letter with its model, prompt version and number check; and any person's
decision, with their name. Every entry carries the time it was written. Read-only; nothing here is recomputed.
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

import psycopg
from psycopg.rows import dict_row

AUDIT_VERSION = "audit-export-1.0.0"


def _j(v):
    if isinstance(v, (datetime, date)):
        return v.isoformat()
    if isinstance(v, Decimal):
        return str(v)
    return v


def _row(r: dict) -> dict:
    return {k: _j(v) for k, v in r.items()}


def export(conn: psycopg.Connection, case_id: int) -> dict | None:
    cur = conn.cursor(row_factory=dict_row)
    case = cur.execute("""SELECT c.case_id, c.case_type, c.status, c.opened_at, d.deduction_id, d.claim_number,
                                 d.amount, d.deduction_date, d.status AS deduction_status
                          FROM investigation_case c JOIN deduction d USING (deduction_id)
                          WHERE c.case_id = %s""", (case_id,)).fetchone()
    if case is None:
        return None
    did = case["deduction_id"]
    step = cur.execute("""SELECT r.run_id, r.run_key, r.agent_version, r.started_at AS run_started, s.step_no,
                                 s.idempotency_key, s.started_at, s.finished_at
                          FROM agent_step s JOIN agent_run r USING (run_id) WHERE s.case_id = %s""", (case_id,)).fetchone()
    events = cur.execute("""SELECT audit_event_id, actor_type, actor_id, action, calculation_ids, payload, model_version,
                                   prompt_version, created_at
                            FROM audit_event
                            WHERE case_id = %s
                               OR (case_id IS NULL AND payload->>'deduction_id' = %s::text)
                            ORDER BY created_at, audit_event_id""", (case_id, did)).fetchall()
    rec = next((e for e in events if e["action"] == "recommendation"), None)
    calc_ids = sorted({i for e in events for i in (e["calculation_ids"] or [])})
    calcs = cur.execute("""SELECT calculation_id, kind, formula_version, inputs, result, computed_by, created_at
                           FROM calculation WHERE calculation_id = ANY(%s) ORDER BY calculation_id""", (calc_ids,)).fetchall()
    engine = cur.execute("""SELECT assessment_id, engine_version, verdict, rule, supported_amount, recoverable_amount,
                                   created_at
                            FROM deduction_assessment WHERE deduction_id = %s ORDER BY assessment_id""", (did,)).fetchall()
    letters = [e for e in events if e["action"] == "letter_draft"]
    people = [e for e in events if e["actor_type"] == "human"]
    p = (rec or {}).get("payload") or {}
    return {
        "version": AUDIT_VERSION,
        "case": _row(case),
        "produced_by": ({"run_id": step["run_id"], "run_key": step["run_key"], "agent_version": step["agent_version"],
                         "step": step["step_no"], "idempotency_key": step["idempotency_key"],
                         "started_at": _j(step["started_at"]), "finished_at": _j(step["finished_at"])}
                        if step else
                        {"agent_version": rec["actor_id"] if rec else None,
                         "note": "created before durable runs (decision 143): no run or step record exists"}),
        "inputs": [{"tool": c.get("tool"), "params": c.get("params"), "rows": c.get("rows"), "kind": c.get("kind")}
                   for c in p.get("tool_calls", []) if c.get("tool") != "record"],
        "recommendation": None if rec is None else {
            "action": p.get("action"), "reason": p.get("reason"), "recoverable": p.get("recoverable"),
            "request": p.get("request"), "facts": p.get("facts", []), "agent_version": rec["actor_id"],
            "at": _j(rec["created_at"])},
        "calculations": [_row(c) for c in calcs],
        "checks": {
            "engine": [_row(a) for a in engine],
            "letters": [{"model": (e["payload"] or {}).get("model"), "model_version": e["model_version"],
                         "prompt_version": e["prompt_version"],
                         "numbers_not_in_the_facts": (e["payload"] or {}).get("unsupported"),
                         "passed": not (e["payload"] or {}).get("unsupported"), "at": _j(e["created_at"])}
                        for e in letters],
        },
        "human_decisions": [{"reviewer": e["actor_id"], "action": e["action"],
                             "note": (e["payload"] or {}).get("note"), "at": _j(e["created_at"])} for e in people],
        "timeline": [{"at": _j(e["created_at"]), "actor": e["actor_type"], "who": e["actor_id"], "action": e["action"]}
                     for e in events],
    }
