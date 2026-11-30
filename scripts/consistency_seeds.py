#!/usr/bin/env python3
"""Today's engine against the engine with the invoice-consistency check (docs/decisions.md 126), on
SEEDS (default 8) fresh worlds never used for the Texas/Wisconsin report, compared claim by claim. $0.

    make consistency-seeds              # 8 worlds; the first run loads M5 once into a base database
    make consistency-seeds SEEDS=12

Seeds start at 301 (worlds) and 3001 (evidence): neither agent-seeds' range (101+, 2001+) nor the
main world's (7). The main database is never touched except to store the pooled report.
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
from cpgos.finance import consistency_seeds as cs  # noqa: E402
from cpgos.finance.evaluate import REPORT_REGIONS  # noqa: E402
from cpgos.finance.world import WorldConfig, weekly_sales_from_parquet  # noqa: E402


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
    rows: list[dict] = []
    for i in range(n):
        ws, es = 301 + i, 3001 + i
        db = f"{main_db}_cseed{ws}"
        t0 = time.time()
        with psycopg.connect(admin, autocommit=True) as a:
            a.execute(f'DROP DATABASE IF EXISTS "{db}" WITH (FORCE)')
            a.execute(f'CREATE DATABASE "{db}" TEMPLATE "{base}"')
        try:
            cfg = WorldConfig(seed=ws)
            sales = weekly_sales_from_parquet(pq, cfg.weeks, cfg.n_skus, cfg.seed)
            with psycopg.connect(_url(url, db), autocommit=True) as c:
                got = cs.run_world(c, sales, ws, es)
            rows += got
            p = cs.pool(got)
            print(f"world {i + 1}/{n} (seeds {ws}, {es}): {p['claims']} claims, false disputes today "
                  f"{p['old']['false_disputes']['k']}/{p['old']['false_disputes']['n']}, with the check "
                  f"{p['new']['false_disputes']['k']}/{p['new']['false_disputes']['n']}  {time.time() - t0:.0f}s",
                  flush=True)
        finally:
            if os.environ.get("KEEP") != "1":
                with psycopg.connect(admin, autocommit=True) as a:
                    a.execute(f'DROP DATABASE IF EXISTS "{db}" WITH (FORCE)')
    body = {"version": cs.CONSISTENCY_SEEDS_VERSION, "worlds": n,
            "seeds": {"world": [301 + i for i in range(n)], "evidence": [3001 + i for i in range(n)]},
            "all_regions": cs.pool(rows), "report_regions": cs.pool(rows, REPORT_REGIONS), "claims": rows}
    with psycopg.connect(url, autocommit=True) as c:
        rid = c.execute("INSERT INTO eval.report (kind, code_version, body) VALUES ('consistency_seeds', %s, %s) "
                        "RETURNING report_id", (code_version(), Jsonb(json.loads(json.dumps(body, default=str))))).fetchone()[0]
    a_ = body["all_regions"]
    old, new, pd, pa = a_["old"], a_["new"], a_["paired"]["false_disputes"], a_["paired"]["false_approvals"]
    print(f"\nreport {rid}: {cs.CONSISTENCY_SEEDS_VERSION} on {n} fresh worlds, {a_['claims']} claims, all new to both")
    print(f"  valid claims disputed   today {old['false_disputes']['k']}/{old['false_disputes']['n']} {old['false_disputes']['ci95']}"
          f"   with the check {new['false_disputes']['k']}/{new['false_disputes']['n']} {new['false_disputes']['ci95']}")
    print(f"  invalid claims approved today {old['false_approvals']['k']}/{old['false_approvals']['n']}"
          f"   with the check {new['false_approvals']['k']}/{new['false_approvals']['n']}")
    print(f"  same claims, wrong for only one: disputes today-only {pd['old_only']}, check-only {pd['new_only']}"
          f" (exact McNemar p = {pd['p_value']}); approvals today-only {pa['old_only']}, check-only {pa['new_only']}")
    print(f"  today's false disputes became: {a_['old_false_disputes_became']}")
    print(f"  new false disputes the check introduced: {a_['new_false_disputes_that_were_not_old']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
