"""Score the context layer once on the design ledger (docs/decisions.md 142).

    .venv/bin/python scripts/context_eval.py --api http://127.0.0.1:8765

1. Point-in-time: 1,000 random (case, as-of) pairs, seed 142; zero leaks and full counts required.
2. Today's agent: for every case, records its tools would read that had not arrived when the claim did.
3. Latency: the context endpoint over HTTP at 1, 8 and 32 concurrent clients, 1,000 requests each.
Saves one eval.report (kind 'context') and prints it.
"""

from __future__ import annotations

import argparse
import json
import random
import statistics
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import httpx  # noqa: E402
from psycopg.types.json import Jsonb  # noqa: E402

from cpgos import context, db  # noqa: E402
from cpgos.context_audit import agent_reads_unknown, completeness, leaks  # noqa: E402

SEED, PAIRS, REQUESTS, LEVELS, BAR_MS = 142, 1000, 1000, (1, 8, 32), 300


def pct(xs: list[float], p: float) -> float:
    xs = sorted(xs)
    return round(xs[min(len(xs) - 1, int(round(p / 100 * (len(xs) - 1))))], 1)


def point_in_time(conn) -> dict:
    cases = conn.execute("""SELECT c.case_id, d.deduction_date, coalesce(d.period_start, d.deduction_date)
                            FROM investigation_case c JOIN deduction d USING (deduction_id) ORDER BY 1""").fetchall()
    rng = random.Random(SEED)
    bad_leak, bad_count, rows, failures = 0, 0, 0, []
    for _ in range(PAIRS):
        cid, arrived, p0 = rng.choice(cases)
        lo, hi = p0 - timedelta(days=60), arrived + timedelta(days=90)
        as_of = lo + timedelta(days=rng.randint(0, (hi - lo).days))
        ctx = context.assemble(conn, cid, as_of)
        lk, cm = leaks(conn, ctx), completeness(conn, ctx)
        bad_leak += bool(lk)
        bad_count += bool(cm)
        rows += sum(s["count"] for s in ctx["sources"])
        if (lk or cm) and len(failures) < 10:
            failures.append({"case_id": cid, "as_of": as_of.isoformat(), "leaks": lk, "counts": cm})
    return {"pairs": PAIRS, "cases": len(cases), "records_returned": rows, "pairs_with_leak": bad_leak,
            "pairs_with_missing": bad_count, "passed": bad_leak == 0 and bad_count == 0, "failures": failures}


def todays_agent(conn) -> dict:
    ids = [r[0] for r in conn.execute("SELECT case_id FROM investigation_case ORDER BY 1")]
    kinds: dict[str, int] = {}
    hit = 0
    for cid in ids:
        found = agent_reads_unknown(conn, cid)
        hit += bool(found)
        for f in found:
            k = f.split(" ", 1)[1]
            kinds[k] = kinds.get(k, 0) + 1
    return {"cases": len(ids), "cases_reading_unarrived": hit, "by_kind": kinds}


def latency(api: str, conn) -> dict:
    ids = [r[0] for r in conn.execute("SELECT case_id FROM investigation_case ORDER BY 1")]
    rng = random.Random(SEED)
    out = {}
    with httpx.Client(timeout=30) as warm:
        for cid in ids[:20]:
            warm.get(f"{api}/api/cases/{cid}/context").raise_for_status()
    for level in LEVELS:
        picks = [rng.choice(ids) for _ in range(REQUESTS)]
        client = httpx.Client(timeout=60, limits=httpx.Limits(max_connections=level))

        def one(cid):
            t0 = time.perf_counter()
            r = client.get(f"{api}/api/cases/{cid}/context")
            r.raise_for_status()
            return (time.perf_counter() - t0) * 1000

        t0 = time.perf_counter()
        with ThreadPoolExecutor(level) as ex:
            ms = list(ex.map(one, picks))
        wall = time.perf_counter() - t0
        client.close()
        out[str(level)] = {"p50_ms": pct(ms, 50), "p95_ms": pct(ms, 95), "mean_ms": round(statistics.mean(ms), 1),
                           "requests_per_s": round(REQUESTS / wall, 1)}
    out["bar"] = {"p95_ms_at_8": BAR_MS, "passed": out["8"]["p95_ms"] <= BAR_MS}
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--api", required=True, help="a running API, e.g. http://127.0.0.1:8765")
    a = ap.parse_args()
    with db.connect() as conn:
        body = {"version": context.CONTEXT_VERSION, "decision": 142, "point_in_time": point_in_time(conn),
                "todays_agent": todays_agent(conn), "latency": latency(a.api, conn),
                "where": "one laptop, one API process, one database connection per request"}
        rid = conn.execute("INSERT INTO eval.report (kind, code_version, body) VALUES ('context', %s, %s) RETURNING report_id",
                           (context.CONTEXT_VERSION, Jsonb(body))).fetchone()[0]
        conn.commit()
    print(json.dumps({"report_id": rid} | body, indent=2, default=str))


if __name__ == "__main__":
    main()
