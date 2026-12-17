"""Decision 151, measured once: stream every POS week through a local Redpanda node into a copy of the database.

    make stream-setup && make stream-up && make live-features-run      # writes reports/live-features-1.0.0.json

Example: event 41,207 (store 7, item 33, the week of 2016-01-11) is published at 10:00:41.207 and its batch
commits at 10:00:41.260: the live features were 0.053 s behind for that event. Afterwards the four checks of
decision 151 run on the copy, and the copy and the topic are dropped. The original database is only read.
"""

from __future__ import annotations

import json
import multiprocessing as mp
import pickle
import random
import statistics
import sys
import tempfile
import time
from datetime import timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import psycopg  # noqa: E402

from cpgos import bench, db  # noqa: E402
from cpgos.stream import features as F  # noqa: E402

VERSION = "live-features-1.0.0"
BOOTSTRAP = "127.0.0.1:19092"
RATE = 1000                 # events a second, steady
PARTITIONS = 3
MAX_BATCH = 500
SEED, LEAK_PAIRS = 151, 200
CONSUMER = {"auto.offset.reset": "earliest", "enable.auto.commit": False,
            "fetch.wait.max.ms": 10}   # the default waits up to 500 ms to fill a fetch; set before measuring
COPY = "cpgos_live_151"


def admin_url() -> str:
    return psycopg.conninfo.make_conninfo(db.database_url(), dbname="postgres")


def make_copy() -> str:
    source = psycopg.conninfo.conninfo_to_dict(db.database_url())["dbname"]
    with psycopg.connect(admin_url(), autocommit=True) as a:
        a.execute(f'DROP DATABASE IF EXISTS "{COPY}" WITH (FORCE)')
        a.execute(f'CREATE DATABASE "{COPY}" TEMPLATE "{source}"')   # never written to: the original
    url = psycopg.conninfo.make_conninfo(db.database_url(), dbname=COPY)
    with psycopg.connect(url, autocommit=True) as c:
        c.execute("TRUNCATE feature_stream_receipt, store_feature_live, store_feature_history")
        c.execute("TRUNCATE evidence.pos_week")                     # it points at the POS rows; copy only
        c.execute("DELETE FROM retailer_pos_week")
    return url


def drop_copy() -> None:
    with psycopg.connect(admin_url(), autocommit=True) as a:
        a.execute(f'DROP DATABASE IF EXISTS "{COPY}" WITH (FORCE)')


def source_rows() -> list[dict]:
    with psycopg.connect(db.database_url()) as c:
        cols = ("store_id", "sku_id", "week_start", "units", "dataset_version_id")
        rows = [dict(zip(cols, r)) for r in c.execute(
            "SELECT store_id, sku_id, week_start, units, dataset_version_id FROM retailer_pos_week")]
    rows.sort(key=lambda r: (F.known_on(r["week_start"]), r["store_id"], r["sku_id"]))   # the order weeks become known
    return rows


def _consume(args):
    """Consumer process: batches -> apply (one transaction) -> commit offsets. Records seconds behind per event."""
    url, topic, group, stop, out_path, applied_counter, assigned = args
    from confluent_kafka import Consumer
    c = Consumer({"bootstrap.servers": BOOTSTRAP, "group.id": group, **CONSUMER})
    c.subscribe([topic], on_assign=lambda consumer, parts: assigned.set())
    behind, batches, applied = [], 0, 0
    with psycopg.connect(url, autocommit=True) as conn:
        while not stop.is_set():
            msgs = [m for m in c.consume(MAX_BATCH, timeout=0.05) if m.error() is None]
            if not msgs:
                continue
            events = [F.decode(m.topic(), m.partition(), m.offset(), m.timestamp()[1], m.value()) for m in msgs]
            n = F.apply(conn, events)                    # committed when this returns
            done = time.time()
            c.commit(asynchronous=False)
            behind.extend(done - e.produced_ms / 1000 for e in events)
            batches += 1
            applied += n
            applied_counter.value = applied
    c.close()
    Path(out_path).write_bytes(pickle.dumps({"behind_s": behind, "batches": batches, "applied": applied}))


def run_consumer(ctx, url, topic, group, expected, timeout_s):
    stop, counter, assigned = ctx.Event(), ctx.Value("q", 0), ctx.Event()
    out = tempfile.NamedTemporaryFile(suffix=".pkl", delete=False).name
    p = ctx.Process(target=_consume, args=((url, topic, group, stop, out, counter, assigned),))
    p.start()
    if not assigned.wait(60):
        raise SystemExit("the consumer was never given its partitions")
    return p, stop, counter, out


def finish_consumer(p, stop, out):
    stop.set()
    p.join(60)
    res = pickle.loads(Path(out).read_bytes())
    Path(out).unlink()
    return res


def wait_for(counter, target, timeout_s, idle_s=None):
    t0, last, last_change = time.time(), -1, time.time()
    while time.time() - t0 < timeout_s:
        v = counter.value
        if v != last:
            last, last_change = v, time.time()
        if v >= target:
            return True
        if idle_s is not None and time.time() - last_change > idle_s:
            return False
        time.sleep(0.2)
    return False


def pct(xs, p):
    xs = sorted(xs)
    return round(xs[min(len(xs) - 1, int(round(p / 100 * (len(xs) - 1))))], 3)


def main() -> int:
    smoke = "--smoke" in sys.argv         # development only: 2 stores, 12 weeks, no report
    path = ROOT / "reports" / f"{VERSION}.json"
    if path.exists() and not smoke:
        print(f"already measured ({path.relative_to(ROOT)}); measured once")
        return 1
    from confluent_kafka import Producer
    from confluent_kafka.admin import AdminClient, NewTopic

    rows = source_rows()
    if smoke:
        keep = sorted({r["store_id"] for r in rows})[:2]
        weeks = sorted({r["week_start"] for r in rows})[:12]
        rows = [r for r in rows if r["store_id"] in keep and r["week_start"] in weeks]
    url = make_copy()
    topic, ctx = f"pos-live-{int(time.time())}", mp.get_context("spawn")
    adm = AdminClient({"bootstrap.servers": BOOTSTRAP})
    adm.create_topics([NewTopic(topic, num_partitions=PARTITIONS, replication_factor=1)])[topic].result()
    try:
        quiet = bench.wait_until_quiet()
        p, stop, counter, out = run_consumer(ctx, url, topic, f"{topic}-live", len(rows), 600)
        prod = Producer({"bootstrap.servers": BOOTSTRAP, "linger.ms": 0, "acks": "all"})
        with bench.CpuSampler() as cpu:
            t0 = time.time()
            for i, r in enumerate(rows):
                wait = t0 + i / RATE - time.time()
                if wait > 0:
                    time.sleep(wait)
                key, value = F.encode(r)
                prod.produce(topic, key=key, value=value, timestamp=int(time.time() * 1000))
                prod.poll(0)
            prod.flush(60)
            published_s = time.time() - t0
            all_in = wait_for(counter, len(rows), 600)
            wall_s = time.time() - t0
        live = finish_consumer(p, stop, out)

        with psycopg.connect(url, autocommit=True) as conn:
            check1 = F.compare_live_and_training(conn)
            stores = [r[0] for r in conn.execute("SELECT DISTINCT store_id FROM retailer_pos_week ORDER BY 1")]
            first, last = rows[0]["week_start"], rows[-1]["week_start"]
            days = [first + timedelta(days=d) for d in range((F.known_on(last) - first).days + 8)]
            rng = random.Random(SEED)
            pairs = [(rng.choice(stores), rng.choice(days)) for _ in range(LEAK_PAIRS)]
            check2 = F.future_leak_check(conn, pairs)
            got = conn.execute("SELECT store_id, sku_id, week_start, units FROM retailer_pos_week ORDER BY 1, 2, 3").fetchall()
            want = sorted((r["store_id"], r["sku_id"], r["week_start"], r["units"]) for r in rows)
            check3 = {"rows": len(got), "expected": len(want), "equal": got == want}
            late = conn.execute("SELECT coalesce(sum(late_events), 0) FROM store_feature_live").fetchone()[0]
            before = F.state_fingerprint(conn)

        # check 4: a new consumer group reads the whole topic from the start again
        p2, stop2, counter2, out2 = run_consumer(ctx, url, topic, f"{topic}-replay", len(rows), 600)
        with psycopg.connect(url, autocommit=True) as conn:
            t_r = time.time()
            while time.time() - t_r < 600:                 # replay applies 0, so watch the consumer's offsets
                time.sleep(2)
                lag = sum(max(0, hi - (o.offset if o.offset >= 0 else 0)) for o in _committed(topic, f"{topic}-replay")
                          for hi in [_high(topic, o.partition)])
                if lag == 0:
                    break
            replay = finish_consumer(p2, stop2, out2)
            after = F.state_fingerprint(conn)
        check4 = {"events_reread": len(replay["behind_s"]), "applied_again": replay["applied"],
                  "unchanged": after == before}

        behind = live["behind_s"]
        report = {
            "version": VERSION, "events": len(rows), "stores": len(stores), "rate_per_s": RATE,
            "partitions": PARTITIONS, "consumer_config": CONSUMER, "max_batch": MAX_BATCH,
            "all_applied": all_in, "applied": live["applied"], "batches": live["batches"],
            "published_s": round(published_s, 1), "wall_s": round(wall_s, 1),
            "consumer_events_per_s": round(live["applied"] / wall_s, 1),
            "seconds_behind": {"p50": pct(behind, 50), "p95": pct(behind, 95), "max": pct(behind, 100),
                               "mean": round(statistics.fmean(behind), 3)},
            "late_events": late,
            "checks": {"1_same_values_same_moment": check1, "2_no_future_data": check2,
                       "3_pos_table_equal": check3, "4_replay_changes_nothing": check4},
            "machine": {"before_start": quiet, "during_run": cpu.report(), "docker": bench.docker_context()},
        }
        report["passed"] = (all_in and check1["mismatch_count"] == 0 and check1["compared"] > 0
                            and check2["moved"] == 0 and check3["equal"] and check4["applied_again"] == 0
                            and check4["unchanged"] and check4["events_reread"] == len(rows))
        if not smoke:
            path.write_text(json.dumps(report, indent=1, default=str))
        print(json.dumps(report, indent=1, default=str))
        return 0
    finally:
        adm.delete_topics([topic])
        drop_copy()


def _committed(topic, group):
    from confluent_kafka import Consumer, TopicPartition
    c = Consumer({"bootstrap.servers": BOOTSTRAP, "group.id": group, "enable.auto.commit": False})
    try:
        return c.committed([TopicPartition(topic, i) for i in range(PARTITIONS)], timeout=10)
    finally:
        c.close()


def _high(topic, partition):
    from confluent_kafka import Consumer, TopicPartition
    c = Consumer({"bootstrap.servers": BOOTSTRAP, "group.id": "watermarks", "enable.auto.commit": False})
    try:
        return c.get_watermark_offsets(TopicPartition(topic, partition), timeout=10)[1]
    finally:
        c.close()


if __name__ == "__main__":
    sys.exit(main())
