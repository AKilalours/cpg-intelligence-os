"""Many retailers at once: a load test of document ingestion (docs/decisions.md 150).

    .venv/bin/python scripts/ingest_load.py --workers 20      # one level, on a fresh database; writes its report

Example: retailer 07 emails advice R07-00042 (3 invoice lines, net 1,234.50) at the same instant as 9,999 other
advices and the bank's 20 credit files. A worker process picks it up, calls cash_intake.load_email, and the advice
waits until the bank file with credit R07-00042 for 1,234.50 lands; then it becomes one payment with 3 lines.
Afterwards SQL checks that nothing was lost and nothing was written twice.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import pickle
import tempfile
import multiprocessing as mp
import random
import statistics
import sys
import time
from datetime import date
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import psycopg  # noqa: E402

from cpgos import bench, db  # noqa: E402
from cpgos.ingest import bai2, cash_intake  # noqa: E402
from cpgos.ingest import email_advice as ea  # noqa: E402

SEED, RETAILERS, PER_RETAILER, RESENT_ADVICES, RESENT_FILES = 150, 20, 500, 200, 2
VERSION = "ingest-load-1.2.0"   # 1.1.0: busy-machine guard, CPU recording; 1.2.0: wrong answers to re-sends (decision 150)
DAY = date(2016, 3, 1)


def retailer(r: int) -> str:
    return f"Retailer {r:02d}"


def domain(r: int) -> str:
    return f"retailer{r:02d}.example"


def build(rng: random.Random) -> tuple[list[tuple[str, str, bytes]], int]:
    """(kind, name, bytes) for every document, and the number of remittance lines expected."""
    docs, lines_expected = [], 0
    for r in range(1, RETAILERS + 1):
        credits = []
        for k in range(PER_RETAILER):
            ref = f"R{r:02d}-{k:05d}"
            lines = []
            for n in range(rng.randint(1, 4)):
                gross = Decimal(rng.randint(5_000, 500_000)) / 100
                ded = Decimal(rng.randint(0, int(gross * 10))) / 100
                lines.append({"ref": f"INV-{r:02d}{k:05d}{n}", "code": rng.choice(["DMG", "PRM", "SHT", ""]) or None,
                              "gross": gross, "deduction": ded, "net": gross - ded})
            lines_expected += len(lines)
            docs.append(("advice", f"{ref}.eml", ea.write(f"remittance@{domain(r)}", ref, lines)))
            credits.append({"type_code": "165", "amount": sum((x["net"] for x in lines), Decimal(0)),
                            "bank_reference": f"B{r:02d}{k:05d}", "payment_reference": ref,
                            "originator": retailer(r)})
        docs.append(("bank", f"bank-{r:02d}.bai", bai2.write(credits, DAY).encode()))
    return docs, lines_expected


def _worker(args):
    url, q, ready, go, t0, path = args
    items = pickle.loads(Path(path).read_bytes())  # the parent's exact bytes (MIME boundaries are random), read before the clock
    out = []
    with psycopg.connect(url, autocommit=True) as conn:
        ready.put(1)
        go.wait()
        t0 = t0.value
        while True:
            i = q.get()
            if i is None:
                break
            kind, name, raw = items[i]
            start = time.time()
            err = None
            try:
                if kind == "advice":
                    status = cash_intake.load_email(conn, raw, name)["status"]
                else:
                    status = cash_intake.load_bank_file(conn, raw.decode(), name)["status"]
            except Exception as e:                     # recorded, never retried (decision 150)
                status, err = "error", f"{type(e).__name__}: {str(e).splitlines()[0][:200]}"
                if conn.info.transaction_status != psycopg.pq.TransactionStatus.IDLE:
                    conn.rollback()
            out.append({"i": i, "kind": kind, "status": status, "start": start - t0, "end": time.time() - t0,
                        "error": err})
    return out


FIRST = {"waiting", "held", "loaded"}          # a document's one real load
RESENT = {"already_loaded", "being_loaded"}     # the only right answers to a copy


def wrong_answers(res: list[dict]) -> int:
    """Per document: exactly one first load, every other copy answered already/being loaded (harness 1.2.0)."""
    by_doc: dict[int, list[str]] = {}
    for r in res:
        by_doc.setdefault(r["i"], []).append(r["status"])
    wrong = 0
    for statuses in by_doc.values():
        firsts = sum(s in FIRST for s in statuses)
        wrong += abs(firsts - 1) + sum(s not in FIRST | RESENT for s in statuses)
    return wrong


def pct(xs, p):
    xs = sorted(xs)
    return round(xs[min(len(xs) - 1, int(round(p / 100 * (len(xs) - 1))))] * 1000, 1)


def fresh_db(name: str) -> str:
    base = db.database_url()
    admin = psycopg.conninfo.make_conninfo(base, dbname="postgres")
    with psycopg.connect(admin, autocommit=True) as a:
        a.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
        a.execute(f'CREATE DATABASE "{name}"')
    url = psycopg.conninfo.make_conninfo(base, dbname=name)
    with psycopg.connect(url) as c:
        db.migrate(c)
        c.commit()
    with psycopg.connect(url, autocommit=True) as c:
        for r in range(1, RETAILERS + 1):
            c.execute("INSERT INTO trading_partner (name, partner_type) VALUES (%s, 'retailer')", (retailer(r),))
            cash_intake.register_sender_domain(c, retailer(r), domain(r))
    return url


def drop_db(name: str) -> None:
    admin = psycopg.conninfo.make_conninfo(db.database_url(), dbname="postgres")
    with psycopg.connect(admin, autocommit=True) as a:
        a.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')


def checks(url: str, lines_expected: int, shas: set[str]) -> dict:
    n = RETAILERS * PER_RETAILER
    with psycopg.connect(url) as c:
        q = lambda s: c.execute(s).fetchone()  # noqa: E731
        adv, adv_distinct, adv_applied = q("""SELECT count(*), count(DISTINCT sha256), count(*) FILTER (WHERE status = 'applied')
                                             FROM remittance_advice""")
        cr, cr_applied = q("SELECT count(*), count(*) FILTER (WHERE status = 'applied') FROM bank_credit")
        pay, pay_distinct = q("SELECT count(*), count(DISTINCT (partner_id, payment_reference)) FROM payment")
        ln, ln_distinct = q("SELECT count(*), count(DISTINCT (payment_id, line_number)) FROM remittance_line")
        files = q("""SELECT count(*) FROM ingestion_run r JOIN dataset_version v USING (dataset_version_id)
                     WHERE v.dataset_key = 'bai2' AND r.status = 'succeeded'""")[0]
        waiting = q("""SELECT (SELECT count(*) FROM remittance_advice WHERE status <> 'applied')
                            + (SELECT count(*) FROM bank_credit WHERE status <> 'applied')""")[0]
        present = {r[0] for r in c.execute("SELECT sha256 FROM remittance_advice")}
        refs = {r[0] for r in c.execute("SELECT payment_reference FROM bank_credit")}
    lost = len(shas - present) + (n - len(refs)) + (n - adv_applied)
    dup = len(present - shas) + (adv - adv_distinct) + (cr - len(refs)) + (pay - pay_distinct) + (ln - ln_distinct) + max(0, pay - n) + max(0, ln - lines_expected) \
        + max(0, files - RETAILERS)
    return {"advices_missing": len(shas - present), "advices_not_sent_but_present": len(present - shas), "advices": adv, "advices_applied": adv_applied, "credits": cr, "credits_applied": cr_applied,
            "payments": pay, "lines": ln, "lines_expected": lines_expected, "bank_files_loaded": files,
            "left_waiting_or_held": waiting, "lost": lost, "duplicates": dup,
            "payments_short": n - pay, "lines_short": lines_expected - ln}


def deadlocks(url: str) -> int:
    with psycopg.connect(url) as c:
        return c.execute("SELECT deadlocks FROM pg_stat_database WHERE datname = current_database()").fetchone()[0]


def run(workers: int, quiet: dict | None = None) -> dict:
    rng = random.Random(SEED)
    docs, lines_expected = build(rng)
    advices = [i for i, d in enumerate(docs) if d[0] == "advice"]
    banks = [i for i, d in enumerate(docs) if d[0] == "bank"]
    order = list(range(len(docs))) + rng.sample(advices, RESENT_ADVICES) + rng.sample(banks, RESENT_FILES)
    rng.shuffle(order)
    name = f"cpgos_load_{workers}"
    url = fresh_db(name)
    d0 = deadlocks(url)
    ctx = mp.get_context("spawn")
    tmp = tempfile.NamedTemporaryFile(suffix=".pkl", delete=False)
    tmp.write(pickle.dumps(docs)); tmp.close()
    with ctx.Manager() as m:
        q, ready, go, t0 = m.Queue(), m.Queue(), m.Event(), m.Value("d", 0.0)
        for i in order:
            q.put(i)
        for _ in range(workers):
            q.put(None)
        with ctx.Pool(workers) as pool:
            pending = pool.map_async(_worker, [(url, q, ready, go, t0, tmp.name)] * workers)
            for _ in range(workers):
                ready.get()                         # every worker connected, documents built
            with bench.CpuSampler() as cpu:
                t0.value = start = time.time()      # every item "arrives" now
                go.set()
                parts = pending.get()
                wall = time.time() - start
    Path(tmp.name).unlink()
    res = sorted((r for p in parts for r in p), key=lambda r: r["end"])
    errors = [r for r in res if r["error"]]
    kinds: dict[str, int] = {}
    for r in errors:
        k = r["error"].split(":")[0]
        kinds[k] = kinds.get(k, 0) + 1
    adv = [r for r in res if r["kind"] == "advice" and r["status"] != "already_loaded"]
    svc = [r["end"] - r["start"] for r in adv]
    by_thousand = [pct([r["end"] - r["start"] for r in adv[k:k + 1000]], 95) for k in range(0, len(adv), 1000)]
    banks_t = [r["end"] - r["start"] for r in res if r["kind"] == "bank" and r["status"] == "loaded"]
    out = {
        "version": VERSION, "workers": workers, "documents": RETAILERS * PER_RETAILER, "bank_files": RETAILERS,
        "resent_advices": RESENT_ADVICES, "resent_files": RESENT_FILES, "items_sent": len(order),
        "wall_s": round(wall, 1), "documents_per_minute": round(RETAILERS * PER_RETAILER / wall * 60),
        "per_document_ms": {"p50": pct(svc, 50), "p95": pct(svc, 95), "max": pct(svc, 100)},
        "arrival_to_done_ms": {"p50": pct([r["end"] for r in adv], 50), "p95": pct([r["end"] for r in adv], 95)},
        "p95_ms_by_each_1000_documents_done": by_thousand,
        "bank_file_ms": {"p50": pct(banks_t, 50), "max": pct(banks_t, 100)} if banks_t else None,
        "statuses": {s: sum(1 for r in res if r["status"] == s) for s in sorted({r["status"] for r in res})},
        "errors": len(errors), "errors_by_kind": kinds,
        "first_error": None if not errors else min(errors, key=lambda r: r["end"]) | {"name": docs[min(errors, key=lambda r: r["end"])["i"]][1]},
        "deadlocks": deadlocks(url) - d0,
        "machine": {"before_start": quiet, "during_run": cpu.report(), "docker": bench.docker_context()},
        "checks": checks(url, lines_expected, {hashlib.sha256(docs[i][2]).hexdigest() for i in advices}),
    }
    c = out["checks"]
    out["wrong_answers_to_resends"] = wrong_answers(res)
    out["passed"] = c["lost"] == 0 and c["duplicates"] == 0 and out["errors"] == 0 and out["wrong_answers_to_resends"] == 0
    drop_db(name)
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--workers", type=int, required=True)
    ap.add_argument("--label", default="", help="a separate labelled run, e.g. fix (decision 150); never replaces a report")
    ap.add_argument("--smoke", action="store_true", help="2 retailers x 20 documents, no report (development only)")
    a = ap.parse_args()
    if a.smoke:
        global RETAILERS, PER_RETAILER, RESENT_ADVICES, RESENT_FILES
        RETAILERS, PER_RETAILER, RESENT_ADVICES, RESENT_FILES = 2, 20, 3, 1
        print(json.dumps(run(a.workers), indent=1, default=str))
        return 0
    path = ROOT / "reports" / f"{VERSION}_w{a.workers}{'_' + a.label if a.label else ''}.json"
    if path.exists():
        print(f"already measured ({path.relative_to(ROOT)}); measured once per level")
        return 1
    out = run(a.workers, bench.wait_until_quiet()) | ({"label": a.label} if a.label else {})
    path.write_text(json.dumps(out, indent=1, default=str))
    print(json.dumps({k: v for k, v in out.items() if k != "first_error"} | {"first_error": out["first_error"]},
                     indent=1, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main())
