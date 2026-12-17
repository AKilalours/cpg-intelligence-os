"""Live per-store features from a stream, and the same features read "as of" a day for training (decisions.md 151).

Example: the week of 2016-03-07 is known from 2016-03-16 (week start + 9 days). Each of its store-item weeks
arrives as one event. The consumer adds each event's units to store 2's running total for that week, and the live
row then says: latest week 2016-03-07, units that week, units over the 4 weeks ending then. When store 2's first
event of the week of 2016-03-14 (known 2016-03-23) arrives, the live row is first copied into history as "valid
from 2016-03-16". A model trained later reads `training_features(conn, 2, date(2016, 3, 16))`, a separate SQL
recomputation that only uses weeks known by that day, and gets the same five numbers.

No stream client is imported here: the broker side lives in scripts/live_features_run.py, so this module and its
tests run without Redpanda.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import date, timedelta

import psycopg

KNOWN_AFTER = timedelta(days=9)     # decision 142: a POS week is known from week start + 9 days
WINDOW = timedelta(days=21)         # 4 calendar weeks ending the latest known week
FIELDS = ("last_week", "units_last_week", "units_4wk", "weeks_in_4wk", "weeks_known")


def known_on(week_start: date) -> date:
    return week_start + KNOWN_AFTER


@dataclass(frozen=True)
class Event:
    topic: str
    partition: int
    offset: int
    produced_ms: int          # the producer's timestamp, milliseconds since the epoch
    store_id: int
    sku_id: int
    week_start: date
    units: int
    dataset_version_id: int


def encode(row: dict) -> tuple[bytes, bytes]:
    """(key, value) for one store-item week. Keyed by store, so one store's events stay in order on one partition."""
    v = {"store_id": int(row["store_id"]), "sku_id": int(row["sku_id"]), "week_start": str(row["week_start"]),
         "units": int(row["units"]), "dataset_version_id": int(row["dataset_version_id"])}
    return str(v["store_id"]).encode(), json.dumps(v, separators=(",", ":")).encode()


def decode(topic: str, partition: int, offset: int, produced_ms: int, value: bytes) -> Event:
    v = json.loads(value)
    if int(v["units"]) < 0:
        raise ValueError(f"negative units at {topic}/{partition}/{offset}")
    return Event(topic, partition, offset, produced_ms, int(v["store_id"]), int(v["sku_id"]),
                 date.fromisoformat(v["week_start"]), int(v["units"]), int(v["dataset_version_id"]))


def _snapshot(s: dict) -> dict:
    return {k: s[k] for k in FIELDS}


def _derive(s: dict) -> dict:
    s["units_last_week"] = s["recent"].get(s["last_week"], 0)
    s["units_4wk"] = sum(s["recent"].values())
    s["weeks_in_4wk"] = len(s["recent"])
    return s


def apply(conn: psycopg.Connection, events: list[Event]) -> int:
    """Apply one batch in one transaction: POS rows, receipts, live features, history. Returns events applied.

    A replayed event (its receipt already exists) changes nothing. A re-sent week with the same units adds 0.
    Set-based: a fixed handful of round trips per batch, not per event, so the consumer keeps up with the stream.
    """
    if not events:
        return 0
    with conn.transaction():
        fresh = {(t, p, o) for t, p, o in conn.execute(
            """INSERT INTO feature_stream_receipt (topic, partition, "offset", store_id, sku_id, week_start, produced_at)
               SELECT t, p, o, s, k, w, to_timestamp(ms / 1000.0)
               FROM unnest(%s::text[], %s::int[], %s::bigint[], %s::bigint[], %s::bigint[], %s::date[], %s::bigint[])
                    AS x(t, p, o, s, k, w, ms)
               ON CONFLICT DO NOTHING
               RETURNING topic, partition, "offset"
            """,
            [[e.topic for e in events], [e.partition for e in events], [e.offset for e in events],
             [e.store_id for e in events], [e.sku_id for e in events], [e.week_start for e in events],
             [e.produced_ms for e in events]])}
        todo = [e for e in events if (e.topic, e.partition, e.offset) in fresh]
        if not todo:
            return 0
        keys = sorted({(e.store_id, e.sku_id, e.week_start) for e in todo})
        units = {(s, k, w): u for s, k, w, u in conn.execute(
            """SELECT p.store_id, p.sku_id, p.week_start, p.units FROM retailer_pos_week p
               JOIN unnest(%s::bigint[], %s::bigint[], %s::date[]) AS x(s, k, w)
                 ON (p.store_id, p.sku_id, p.week_start) = (x.s, x.k, x.w)
               ORDER BY 1, 2, 3 FOR UPDATE OF p""", [[k[0] for k in keys], [k[1] for k in keys], [k[2] for k in keys]])}
        stores = sorted({e.store_id for e in todo})
        states: dict[int, dict | None] = {s: None for s in stores}
        for sid, vd, lw, wk, recent, late in conn.execute(
                """SELECT store_id, valid_day, last_week, weeks_known, recent, late_events FROM store_feature_live
                   WHERE store_id = ANY(%s) ORDER BY store_id FOR UPDATE""", [stores]):
            states[sid] = {"valid_day": vd, "last_week": lw, "weeks_known": wk, "late_events": late,
                           "recent": {date.fromisoformat(k): int(v) for k, v in recent.items()}}
        history: list[tuple] = []
        seen: set[tuple[int, date]] = set()           # (store, week) applied earlier in this batch, not yet in the table
        for e in todo:
            key = (e.store_id, e.sku_id, e.week_start)
            old_units = units.get(key)
            units[key] = e.units
            s = states[e.store_id]
            day = known_on(e.week_start)
            if s is None:
                s = states[e.store_id] = {"valid_day": day, "last_week": e.week_start, "weeks_known": 0,
                                          "recent": {}, "late_events": 0}
            elif day > s["valid_day"]:                 # a later day begins: what was live until now is history
                history.append((e.store_id, s["valid_day"], *_snapshot(_derive(s)).values()))
                s["valid_day"] = day
            elif day < s["valid_day"]:
                s["late_events"] += 1                  # reported, not handled (decision 151 limits)
            if e.week_start > s["last_week"]:
                s["last_week"] = e.week_start
                s["recent"] = {w: u for w, u in s["recent"].items() if w >= e.week_start - WINDOW}
            in_window = s["last_week"] - WINDOW <= e.week_start <= s["last_week"]
            if old_units is None:                      # a store-item week not on file before: is the week new?
                if in_window:
                    new_week = e.week_start not in s["recent"]
                else:                                  # rare: a late week outside the window; ask the table
                    new_week = (e.store_id, e.week_start) not in seen and not conn.execute(
                        "SELECT EXISTS (SELECT 1 FROM retailer_pos_week WHERE store_id = %s AND week_start = %s)",
                        (e.store_id, e.week_start)).fetchone()[0]
                s["weeks_known"] += new_week
            if in_window:
                s["recent"][e.week_start] = s["recent"].get(e.week_start, 0) + e.units - (old_units or 0)
            seen.add((e.store_id, e.week_start))
        conn.execute("""INSERT INTO retailer_pos_week (store_id, sku_id, week_start, units, dataset_version_id)
                        SELECT s, k, w, u, d FROM unnest(%s::bigint[], %s::bigint[], %s::date[], %s::int[], %s::bigint[])
                             AS x(s, k, w, u, d)
                        ON CONFLICT (store_id, sku_id, week_start)
                        DO UPDATE SET units = EXCLUDED.units, dataset_version_id = EXCLUDED.dataset_version_id
                        WHERE retailer_pos_week.units IS DISTINCT FROM EXCLUDED.units""",
                     _columns({(e.store_id, e.sku_id, e.week_start): (e.units, e.dataset_version_id) for e in todo}))
        if history:
            conn.execute("""INSERT INTO store_feature_history (store_id, valid_day, last_week, units_last_week,
                                units_4wk, weeks_in_4wk, weeks_known)
                            SELECT * FROM unnest(%s::bigint[], %s::date[], %s::date[], %s::bigint[], %s::bigint[],
                                                 %s::int[], %s::int[])
                            ON CONFLICT DO NOTHING""", [list(c) for c in zip(*history)])
        live = []
        for store_id, s in states.items():
            _derive(s)
            live.append((store_id, s["valid_day"], s["last_week"], s["units_last_week"], s["units_4wk"],
                         s["weeks_in_4wk"], s["weeks_known"],
                         json.dumps({w.isoformat(): u for w, u in sorted(s["recent"].items())}), s["late_events"]))
        conn.execute("""INSERT INTO store_feature_live (store_id, valid_day, last_week, units_last_week, units_4wk,
                            weeks_in_4wk, weeks_known, recent, late_events, updated_at)
                        SELECT s, vd, lw, ulw, u4, w4, wk, r::jsonb, late, clock_timestamp()
                        FROM unnest(%s::bigint[], %s::date[], %s::date[], %s::bigint[], %s::bigint[], %s::int[],
                                    %s::int[], %s::text[], %s::int[]) AS x(s, vd, lw, ulw, u4, w4, wk, r, late)
                        ON CONFLICT (store_id) DO UPDATE SET valid_day = EXCLUDED.valid_day,
                            last_week = EXCLUDED.last_week, units_last_week = EXCLUDED.units_last_week,
                            units_4wk = EXCLUDED.units_4wk, weeks_in_4wk = EXCLUDED.weeks_in_4wk,
                            weeks_known = EXCLUDED.weeks_known, recent = EXCLUDED.recent,
                            late_events = EXCLUDED.late_events, updated_at = EXCLUDED.updated_at""",
                     [list(c) for c in zip(*live)])
    return len(todo)


def _columns(rows: dict) -> list[list]:
    """{(store, sku, week): (units, dataset_version)} -> five parallel arrays for unnest (one row per key)."""
    ks = sorted(rows)
    return [[k[0] for k in ks], [k[1] for k in ks], [k[2] for k in ks], [rows[k][0] for k in ks],
            [rows[k][1] for k in ks]]


# ---- serving and training reads -------------------------------------------------------------------------------

def live_features(conn: psycopg.Connection, store_id: int) -> dict | None:
    """What live serving returns now for a store, with the day it is valid for."""
    row = conn.execute(f"SELECT valid_day, {', '.join(FIELDS)} FROM store_feature_live WHERE store_id = %s",
                       (store_id,)).fetchone()
    return None if row is None else {"valid_day": row[0], **dict(zip(FIELDS, row[1:]))}


TRAINING_SQL = """
WITH known AS (                      -- only weeks known by the day: week start + 9 days on or before it
    SELECT week_start, sum(units)::bigint AS units
    FROM retailer_pos_week
    WHERE store_id = %(store)s AND week_start + 9 <= %(day)s
    GROUP BY week_start
), latest AS (SELECT max(week_start) AS lw FROM known)
SELECT latest.lw,
       coalesce((SELECT units FROM known WHERE week_start = latest.lw), 0),
       coalesce((SELECT sum(units) FROM known WHERE week_start BETWEEN latest.lw - 21 AND latest.lw), 0)::bigint,
       (SELECT count(*) FROM known WHERE week_start BETWEEN latest.lw - 21 AND latest.lw)::int,
       (SELECT count(*) FROM known)::int
FROM latest
"""


def training_features(conn: psycopg.Connection, store_id: int, day: date) -> dict | None:
    """The features as of the end of `day`, recomputed from the POS table; never reads the live tables."""
    row = conn.execute(TRAINING_SQL, {"store": store_id, "day": day}).fetchone()
    return None if row is None or row[0] is None else dict(zip(FIELDS, row))


def training_frame(conn: psycopg.Connection, days: list[date]) -> list[dict]:
    """One row per store and day, as a training job would read them: features known by that day only."""
    stores = [r[0] for r in conn.execute("SELECT DISTINCT store_id FROM retailer_pos_week ORDER BY 1")]
    out = []
    for d in days:
        for s in stores:
            f = training_features(conn, s, d)
            if f is not None:
                out.append({"store_id": s, "day": d, **f})
    return out


# ---- the decision 151 checks ----------------------------------------------------------------------------------

def compare_live_and_training(conn: psycopg.Connection) -> dict:
    """Check 1: every history row and every live row equals the training read for that store and day."""
    rows = conn.execute(f"""SELECT store_id, valid_day, {', '.join(FIELDS)} FROM store_feature_history
                            UNION ALL
                            SELECT store_id, valid_day, {', '.join(FIELDS)} FROM store_feature_live""").fetchall()
    mismatches = []
    for store_id, day, *vals in rows:
        served = dict(zip(FIELDS, vals))
        trained = training_features(conn, store_id, day)
        if served != trained:
            mismatches.append({"store_id": store_id, "day": str(day), "served": served, "training": trained})
    return {"compared": len(rows), "identical": len(rows) - len(mismatches), "mismatches": mismatches[:10],
            "mismatch_count": len(mismatches)}


def future_leak_check(conn: psycopg.Connection, pairs: list[tuple[int, date]]) -> dict:
    """Check 2: inflating every week known after the day (then rolling back) must not move the training read."""
    moved = []
    for store_id, day in pairs:
        before = training_features(conn, store_id, day)
        with conn.transaction(force_rollback=True):
            conn.execute("UPDATE retailer_pos_week SET units = units * 1000 + 1 WHERE week_start + 9 > %s", (day,))
            after = training_features(conn, store_id, day)
        if before != after:
            moved.append({"store_id": store_id, "day": str(day), "before": before, "after": after})
    return {"pairs": len(pairs), "moved": len(moved), "examples": moved[:5]}


def state_fingerprint(conn: psycopg.Connection) -> dict:
    """Counts and a hash of every table the consumer writes, for the replay check."""
    q = lambda s: conn.execute(s).fetchone()[0]  # noqa: E731
    return {
        "receipts": q("SELECT count(*) FROM feature_stream_receipt"),
        "pos_rows": q("SELECT count(*) FROM retailer_pos_week"),
        "pos_hash": q("SELECT md5(coalesce(string_agg(concat_ws(',', store_id, sku_id, week_start, units), ';' "
                      "ORDER BY store_id, sku_id, week_start), '')) FROM retailer_pos_week"),
        "history_rows": q("SELECT count(*) FROM store_feature_history"),
        "features_hash": q(f"""SELECT md5(coalesce(string_agg(concat_ws(',', store_id, valid_day, {', '.join(FIELDS)}),
                               ';' ORDER BY store_id, valid_day), '')) FROM (
                               SELECT store_id, valid_day, {', '.join(FIELDS)} FROM store_feature_history
                               UNION ALL SELECT store_id, valid_day, {', '.join(FIELDS)} FROM store_feature_live) t"""),
    }
