"""Check the audit export on every design case once (docs/decisions.md 143) and save the result.

    .venv/bin/python scripts/audit_check.py
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from psycopg.types.json import Jsonb  # noqa: E402

from cpgos import db  # noqa: E402
from cpgos.agent import audit  # noqa: E402


def problems(e: dict) -> list[str]:
    out = []
    if not e["produced_by"].get("agent_version"):
        out.append("no agent version")
    if "run_key" not in e["produced_by"] and "note" not in e["produced_by"]:
        out.append("neither a run nor a note saying there is none")
    if not e["inputs"] or any(i["tool"] is None or i["rows"] is None for i in e["inputs"]):
        out.append("inputs missing")
    if e["recommendation"] is None or not e["recommendation"]["at"]:
        out.append("no recommendation with a time")
    if not e["checks"]["engine"] or any(not a["engine_version"] or not a["created_at"] for a in e["checks"]["engine"]):
        out.append("no engine check with version and time")
    for letter in e["checks"]["letters"]:
        if not (letter["model"] and letter["prompt_version"] and letter["at"]) or letter["numbers_not_in_the_facts"] is None:
            out.append("a letter without model, prompt version, check or time")
    for h in e["human_decisions"]:
        if not (h["reviewer"] and h["at"]):
            out.append("a person's decision without a name or time")
    if any(not t["at"] for t in e["timeline"]):
        out.append("an event without a time")
    return out


def main() -> None:
    with db.connect() as conn:
        conn.autocommit = True
        ids = [r[0] for r in conn.execute("SELECT case_id FROM investigation_case ORDER BY 1")]
        bad, counts = {}, {"cases": len(ids), "with_run": 0, "with_letter": 0, "with_person": 0, "inputs": 0,
                           "calculations": 0}
        for cid in ids:
            e = audit.export(conn, cid)
            p = problems(e)
            if p:
                bad[cid] = p
            counts["with_run"] += "run_key" in e["produced_by"]
            counts["with_letter"] += bool(e["checks"]["letters"])
            counts["with_person"] += bool(e["human_decisions"])
            counts["inputs"] += len(e["inputs"])
            counts["calculations"] += len(e["calculations"])
        body = {"version": audit.AUDIT_VERSION, "decision": 143, **counts, "cases_with_problems": len(bad),
                "examples": dict(list(bad.items())[:10]), "passed": not bad}
        rid = conn.execute("INSERT INTO eval.report (kind, code_version, body) VALUES ('audit_export', %s, %s) "
                           "RETURNING report_id", (audit.AUDIT_VERSION, Jsonb(body))).fetchone()[0]
    print(json.dumps({"report_id": rid} | body, indent=2))


if __name__ == "__main__":
    main()
