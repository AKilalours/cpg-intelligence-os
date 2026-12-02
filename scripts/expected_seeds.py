#!/usr/bin/env python3
"""Expected deductions from the plan (docs/decisions.md 130): today's engine, unchanged, beside an
independent forecast-based flag, on SEEDS (default 8) fresh simulated ledgers never used before. $0.

    make expected-seeds              # 8 ledgers; the first run loads M5 once into a base database
    make expected-seeds SEEDS=12

Seeds start at 901 (world) and 9001 (evidence): none of agent-seeds' (101+, 2001+), consistency-seeds'
(301+, 3001+), model-seeds' (501+, 5001+), or the main ledger's (7). The main database is never touched
except to store the pooled report.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import psycopg  # noqa: E402
from psycopg.types.json import Jsonb  # noqa: E402

from cpgos import config  # noqa: E402
from cpgos.db import code_version, wait_until_ready  # noqa: E402
from cpgos.finance import expected_seeds as es  # noqa: E402
from cpgos.finance.world import WorldConfig, weekly_sales_from_parquet  # noqa: E402
from cpgos.forecast import data as fdata  # noqa: E402


def _url(url: str, db: str) -> str:
    p = urlsplit(url)
    return urlunsplit((p.scheme, p.netloc, "/" + db, p.query, p.fragment))


def _parquet() -> Path:
    found = [p for p in sorted((ROOT / "data/processed/m5/real").glob("*/")) if any(p.glob("store_id=*"))]
    if len(found) != 1:
        raise SystemExit("Expected exactly one M5 Parquet version under data/processed/m5/real/ (make load-m5)")
    return found[0]


def main() -> int:
    url = config.get("CPGOS_DATABASE_URL")
    main_db = urlsplit(url).path.lstrip("/")
    base, admin = f"{main_db}_m5base", _url(url, "postgres")
    n = int(os.environ.get("SEEDS") or 8)
    wait_until_ready(admin)
    with psycopg.connect(admin, autocommit=True) as a:
        have = a.execute("SELECT 1 FROM pg_database WHERE datname = %s", (base,)).fetchone()
    if not have:
        print(f"creating base database {base} with M5 weekly sales (once, about 9 minutes)", flush=True)
        with psycopg.connect(admin, autocommit=True) as a:
            a.execute(f'CREATE DATABASE "{base}"')
        env = {**os.environ, "CPGOS_DATABASE_URL": _url(url, base)}
        for step in ("migrate", "load-m5"):
            if subprocess.run(["make", step], env=env).returncode != 0:
                with psycopg.connect(admin, autocommit=True) as a:
                    a.execute(f'DROP DATABASE IF EXISTS "{base}" WITH (FORCE)')
                print(f"stopped at make {step}; the base database was removed")
                return 1
    pq = _parquet()
    print("loading the cached M5 weekly series for the forecast expectation (data/processed/forecast/m5_weekly.npz)", flush=True)
    w = fdata.load()
    rows: list[dict] = []
    for i in range(n):
        ws, evs = 901 + i, 9001 + i
        db = f"{main_db}_eseed{ws}"
        t0 = time.time()
        with psycopg.connect(admin, autocommit=True) as a:
            a.execute(f'DROP DATABASE IF EXISTS "{db}" WITH (FORCE)')
            a.execute(f'CREATE DATABASE "{db}" TEMPLATE "{base}"')
        try:
            cfg = WorldConfig(seed=ws)
            sales = weekly_sales_from_parquet(pq, cfg.weeks, cfg.n_skus, cfg.seed)
            with psycopg.connect(_url(url, db), autocommit=True) as c:
                got = es.run_world(c, sales, w, ws, evs)
            rows += got
            p = es.pool(got)
            print(f"ledger {i + 1}/{n} (seeds {ws}, {evs}): {p['claims_in_scope']} claims in scope, "
                  f"flag precision {p['flag_precision']['rate']}, recall {p['flag_recall']['rate']}  {time.time() - t0:.0f}s",
                  flush=True)
        finally:
            if os.environ.get("KEEP") != "1":
                with psycopg.connect(admin, autocommit=True) as a:
                    a.execute(f'DROP DATABASE IF EXISTS "{db}" WITH (FORCE)')
    margin = __import__("cpgos.finance.expected", fromlist=["MARGIN"]).MARGIN
    body = {"version": es.EXPECTED_SEEDS_VERSION, "ledgers": n, "margin": str(margin),
            "seeds": {"world": [901 + i for i in range(n)], "evidence": [9001 + i for i in range(n)]},
            "pooled": es.pool(rows), "pooled_pos_descriptive": es.pool_pos_descriptive(rows, margin), "claims": rows}
    with psycopg.connect(url, autocommit=True) as c:
        rid = c.execute("INSERT INTO eval.report (kind, code_version, body) VALUES ('expected_seeds', %s, %s) "
                        "RETURNING report_id", (code_version(), Jsonb(json.loads(json.dumps(body, default=str))))).fetchone()[0]
    p = body["pooled"]
    print(f"\nreport {rid}: {es.EXPECTED_SEEDS_VERSION} on {n} fresh simulated ledgers, "
          f"{p['claims_in_scope']} claims in scope ({p['overclaim_claims']} overclaim, {p['valid_claims']} valid)")
    print(f"  flag precision {p['flag_precision']['rate']} {p['flag_precision']['ci95']}"
          f"   recall {p['flag_recall']['rate']} {p['flag_recall']['ci95']}")
    print(f"  valid claims wrongly flagged: {p['valid_claims_wrongly_flagged']['rate']} {p['valid_claims_wrongly_flagged']['ci95']}"
          f"   (engine's own false-dispute rate: {p['engine_false_dispute_rate']['rate']})")
    print(f"  overclaims the engine alone would not have stopped: {p['engine_missed_overclaims']['k']}/{p['engine_missed_overclaims']['n']}"
          f"; of those, dollars caught before payment ${p['dollars_caught_before_payment']}, still missed ${p['dollars_still_missed']}"
          f" (of ${p['dollars_at_stake_engine_missed']} at stake)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
