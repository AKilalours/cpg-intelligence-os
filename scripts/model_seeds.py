#!/usr/bin/env python3
"""Today's fixed playbook against the model-chosen tool loop (docs/decisions.md 127), on SEEDS (default
2) fresh worlds never used for the Texas/Wisconsin report, compared claim by claim. $0 (Ollama, local).

    make model-seeds              # 2 worlds (a local model loop is slow: tens of minutes, not single digits)
    make model-seeds SEEDS=3

Seeds start at 501 (worlds) and 5001 (evidence): neither agent-seeds' range (101+, 2001+), nor
consistency-seeds' (301+, 3001+), nor the main world's (7). The main database is never touched except
to store the pooled report.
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
from cpgos.agent import model_seeds as ms  # noqa: E402
from cpgos.db import code_version, wait_until_ready  # noqa: E402
from cpgos.finance.evaluate import REPORT_REGIONS  # noqa: E402
from cpgos.finance.world import WorldConfig, weekly_sales_from_parquet  # noqa: E402
from cpgos.llm import LLMError, provider  # noqa: E402


def _url(url: str, db: str) -> str:
    p = urlsplit(url)
    return urlunsplit((p.scheme, p.netloc, "/" + db, p.query, p.fragment))


def _parquet() -> Path:
    found = [p for p in sorted((ROOT / "data/processed/m5/real").glob("*/")) if any(p.glob("store_id=*"))]
    if len(found) != 1:
        raise SystemExit("Expected exactly one M5 Parquet version under data/processed/m5/real/ (make load-m5)")
    return found[0]


def main() -> int:
    p = provider("ollama", model=os.environ.get("CPGOS_MODEL_AGENT_MODEL") or "llama3.1:8b")
    try:
        p.digest()
    except LLMError as e:
        print(f"Ollama is not reachable ({e}). Start it: ollama serve")
        return 1

    url = config.get("CPGOS_DATABASE_URL")
    main_db = urlsplit(url).path.lstrip("/")
    base, admin = f"{main_db}_m5base", _url(url, "postgres")
    n = int(os.environ.get("SEEDS") or 2)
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
        ws, es = 501 + i, 5001 + i
        db = f"{main_db}_mseed{ws}"
        t0 = time.time()
        with psycopg.connect(admin, autocommit=True) as a:
            a.execute(f'DROP DATABASE IF EXISTS "{db}" WITH (FORCE)')
            a.execute(f'CREATE DATABASE "{db}" TEMPLATE "{base}"')
        try:
            cfg = WorldConfig(seed=ws)
            sales = weekly_sales_from_parquet(pq, cfg.weeks, cfg.n_skus, cfg.seed)
            with psycopg.connect(_url(url, db), autocommit=True) as c:
                got = ms.run_world(c, sales, ws, es, p)
            rows += got
            pooled = ms.pool(got)
            print(f"world {i + 1}/{n} (seeds {ws}, {es}): {pooled['claims']} claims, false disputes today "
                  f"{pooled['today']['false_disputes']['k']}/{pooled['today']['false_disputes']['n']}, model "
                  f"{pooled['model']['false_disputes']['k']}/{pooled['model']['false_disputes']['n']}  "
                  f"{(time.time() - t0) / 60:.1f} min", flush=True)
        finally:
            if os.environ.get("KEEP") != "1":
                with psycopg.connect(admin, autocommit=True) as a:
                    a.execute(f'DROP DATABASE IF EXISTS "{db}" WITH (FORCE)')
    body = {"version": ms.MODEL_SEEDS_VERSION, "model": p.model, "worlds": n,
            "seeds": {"world": [501 + i for i in range(n)], "evidence": [5001 + i for i in range(n)]},
            "all_regions": ms.pool(rows), "report_regions": ms.pool(rows, REPORT_REGIONS), "claims": rows}
    with psycopg.connect(url, autocommit=True) as c:
        rid = c.execute("INSERT INTO eval.report (kind, code_version, body) VALUES ('model_seeds', %s, %s) "
                        "RETURNING report_id", (code_version(), Jsonb(json.loads(json.dumps(body, default=str))))).fetchone()[0]
    a_ = body["all_regions"]
    today, model, pd, pa = a_["today"], a_["model"], a_["paired"]["false_disputes"], a_["paired"]["false_approvals"]
    print(f"\nreport {rid}: {ms.MODEL_SEEDS_VERSION} ({p.model}) on {n} fresh worlds, {a_['claims']} claims "
          f"(engine verdict not already valid)")
    print(f"  valid claims disputed   today {today['false_disputes']['k']}/{today['false_disputes']['n']} {today['false_disputes']['ci95']}"
          f"   model {model['false_disputes']['k']}/{model['false_disputes']['n']} {model['false_disputes']['ci95']}")
    print(f"  invalid claims approved today {today['false_approvals']['k']}/{today['false_approvals']['n']}"
          f"   model {model['false_approvals']['k']}/{model['false_approvals']['n']}")
    print(f"  same claims, wrong for only one: disputes today-only {pd['today_only']}, model-only {pd['model_only']}"
          f" (exact McNemar p = {pd['p_value']}); approvals today-only {pa['today_only']}, model-only {pa['model_only']}")
    print(f"  today's false disputes became: {a_['today_false_disputes_became']}")
    print(f"  model tool calls: {a_['model_tool_calls']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
