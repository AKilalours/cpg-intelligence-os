"""On-demand features from three sources in one call, and the same features read "as of" a moment for training
(decisions.md 153).

Example: `server.fetch("forecast", 1, day=date(2016, 3, 16))` returns, for store CA_1 on that day, the warehouse's
latest known week (from `sales_observation`), the live POS numbers (from the stream tables of decision 151) and the
public holidays in California for each of the next 8 weeks (from the public API, cached). The result carries `day`
and `as_of`, the moment the API value was chosen. A training job calls `training_read(conn, "forecast", 1, day,
as_of)` and gets the same `values`, field for field, from separate code: a recomputation from the POS table and
the API payload that was on file at that moment.

Serving never waits more than `budget_s` for the API. When the API is slow or down it serves the last saved payload
and says `stale`; the refresh keeps running in the background and saves when it lands. While one refresh for a year
is in flight, other calls do not wait for it.
"""

from __future__ import annotations

import hashlib
import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeout
from datetime import date, datetime, timedelta, timezone
from typing import Callable

import psycopg
from psycopg.types.json import Jsonb

from cpgos.features import holidays as H
from cpgos.stream import features as F

KNOWN_AFTER = timedelta(days=9)        # decision 142: a week of sales is known from its start + 9 days
TTL_S = 24 * 3600
BUDGET_S = 0.25
BACKOFF_FIRST_S, BACKOFF_CAP_S = 1, 300  # decision 154: after a failure wait 1, 2, 4 ... s, at most 5 minutes
WARM_TIMEOUT_S = 10                      # warm-up waits this long per year, not the call budget
WARM_EVERY_S = 24 * 3600
VIEWS = ("forecast", "cashapp")


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


# ---- the API payloads on file ----------------------------------------------------------------------------------

def _sha(payload) -> str:
    return hashlib.sha256(json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def save_snapshot(conn: psycopg.Connection, key: str, payload, fetched_at: datetime, source: str = H.SOURCE) -> bool:
    """Keep a fetched payload with its fetch time; nothing is added when it equals the latest one on file."""
    sha = _sha(payload)
    with conn.transaction():
        latest = conn.execute("""SELECT sha256 FROM external_feature_snapshot WHERE source = %s AND key = %s
                                 ORDER BY fetched_at DESC LIMIT 1""", (source, key)).fetchone()
        if latest and latest[0] == sha:
            return False
        conn.execute("""INSERT INTO external_feature_snapshot (source, key, fetched_at, payload, sha256)
                        VALUES (%s, %s, %s, %s, %s) ON CONFLICT DO NOTHING""",
                     (source, key, fetched_at, Jsonb(payload), sha))
    return True


def latest_snapshot(conn: psycopg.Connection, key: str, as_of: datetime, source: str = H.SOURCE):
    """(fetched_at, payload) of the latest payload fetched at or before `as_of`, or None."""
    return conn.execute("""SELECT fetched_at, payload FROM external_feature_snapshot WHERE source = %s AND key = %s
                           AND fetched_at <= %s ORDER BY fetched_at DESC LIMIT 1""", (source, key, as_of)).fetchone()


def snapshot_as_of(conn: psycopg.Connection, key: str, as_of: datetime, source: str = H.SOURCE):
    """(payload, backfilled): the latest payload fetched at or before `as_of`; before the first fetch, the earliest
    one, marked backfilled (decision 153 limits). (None, False) when nothing was ever fetched."""
    row = conn.execute("""SELECT payload FROM external_feature_snapshot WHERE source = %s AND key = %s
                          AND fetched_at <= %s ORDER BY fetched_at DESC LIMIT 1""", (source, key, as_of)).fetchone()
    if row:
        return row[0], False
    row = conn.execute("""SELECT payload FROM external_feature_snapshot WHERE source = %s AND key = %s
                          ORDER BY fetched_at LIMIT 1""", (source, key)).fetchone()
    return (row[0], True) if row else (None, False)


# ---- warehouse and live reads (shared by serving and training where the source is the same) --------------------

def warehouse_forecast(conn: psycopg.Connection, store_id: int, day: date) -> dict:
    """Weekly M5 sales known by `day` (week start + 9 days on or before it)."""
    lw = conn.execute("""SELECT max(obs_date) FROM sales_observation
                         WHERE granularity = 'week' AND store_id = %s AND obs_date <= %s""",
                      (store_id, day - KNOWN_AFTER)).fetchone()[0]
    if lw is None:
        return {"wh_last_week": None, "wh_units_last_week": 0, "wh_units_4wk": 0, "wh_units_last_year": 0}
    week = lambda a, b: conn.execute(  # noqa: E731
        """SELECT coalesce(sum(units), 0) FROM sales_observation
           WHERE granularity = 'week' AND store_id = %s AND obs_date BETWEEN %s AND %s""", (store_id, a, b)).fetchone()[0]
    ly = lw - timedelta(weeks=52)
    return {"wh_last_week": lw, "wh_units_last_week": week(lw, lw), "wh_units_4wk": week(lw - timedelta(weeks=3), lw),
            "wh_units_last_year": week(ly, ly)}


def warehouse_cashapp(conn: psycopg.Connection, partner_id: int, day: date) -> dict:
    """The partner's payments and invoices dated in the 90 days up to `day`."""
    since = day - timedelta(days=90)
    p = conn.execute("""SELECT count(*), coalesce(sum(amount), 0) FROM payment
                        WHERE partner_id = %s AND payment_date > %s AND payment_date <= %s""",
                     (partner_id, since, day)).fetchone()
    i = conn.execute("""SELECT count(*), coalesce(sum(total_amount), 0) FROM invoice
                        WHERE partner_id = %s AND invoice_date > %s AND invoice_date <= %s""",
                     (partner_id, since, day)).fetchone()
    return {"payments_90d": p[0], "paid_amount_90d": p[1], "invoices_90d": i[0], "invoiced_amount_90d": i[1]}


def _live_row(conn: psycopg.Connection, store_id: int, day: date) -> tuple[dict | None, date | None]:
    """The online store as of `day`: the live row if it is valid by then, else the history row valid on that day."""
    f = F.live_features(conn, store_id)
    if f is not None and f["valid_day"] <= day:
        vd = f.pop("valid_day")
        return f, vd
    row = conn.execute(f"""SELECT valid_day, {', '.join(F.FIELDS)} FROM store_feature_history
                           WHERE store_id = %s AND valid_day <= %s ORDER BY valid_day DESC LIMIT 1""",
                       (store_id, day)).fetchone()
    return (None, None) if row is None else (dict(zip(F.FIELDS, row[1:])), row[0])


def _prefixed(f: dict | None) -> dict:
    return {f"live_{k}": (None if f is None else f[k]) for k in F.FIELDS}


def _sum_live(rows: list[dict | None]) -> dict:
    got = [r for r in rows if r is not None]
    return {"live_stores": len(got),
            "live_last_week": max((r["last_week"] for r in got), default=None),
            "live_units_last_week": sum(r["units_last_week"] for r in got),
            "live_units_4wk": sum(r["units_4wk"] for r in got)}


def _store(conn: psycopg.Connection, store_id: int) -> str:
    row = conn.execute("SELECT coalesce(region, left(external_code, 2)) FROM store WHERE store_id = %s",
                       (store_id,)).fetchone()
    if row is None:
        raise KeyError(f"store {store_id}")
    return row[0]


def _partner_stores(conn: psycopg.Connection, partner_id: int) -> list[int]:
    return [r[0] for r in conn.execute("SELECT store_id FROM store WHERE partner_id = %s ORDER BY 1", (partner_id,))]


def _api_values(view: str, payloads: list | None, state: str | None, day: date) -> dict:
    if view == "forecast":
        return ({f"holidays_week_{h}": None for h in range(1, 9)} if payloads is None
                else H.forecast_features(payloads, state, day))
    if payloads is None:
        return {"bank_holidays_past_7d": None, "bank_holidays_next_7d": None, "next_business_day": None}
    return H.cashapp_features(payloads, day)


# ---- training: everything recomputed, the API read from what was on file at the moment --------------------------

def training_read(conn: psycopg.Connection, view: str, entity_id: int, day: date, as_of: datetime) -> dict:
    """The values a training job reads for (view, entity) on `day`, with the API as it was at `as_of`."""
    payloads, backfilled = [], False
    for y in H.years_for(day):
        p, b = snapshot_as_of(conn, H.key(y), as_of)
        if p is None:
            payloads = None
            break
        payloads.append(p)
        backfilled |= b
    if view == "forecast":
        state = _store(conn, entity_id)
        values = {**warehouse_forecast(conn, entity_id, day),
                  **_prefixed(F.training_features(conn, entity_id, day)),
                  **_api_values(view, payloads, state, day)}
    elif view == "cashapp":
        values = {**warehouse_cashapp(conn, entity_id, day),
                  **_sum_live([F.training_features(conn, s, day) for s in _partner_stores(conn, entity_id)]),
                  **_api_values(view, payloads, None, day)}
    else:
        raise ValueError(view)
    return {"view": view, "id": entity_id, "day": day, "as_of": as_of, "values": values,
            "api": "missing" if payloads is None else ("backfilled" if backfilled else "on_file")}


# ---- serving -----------------------------------------------------------------------------------------------------

class Backoff:
    """A circuit breaker for the API (decision 154). Example: a failure at 10:00:00 closes the API to calls until
    10:00:01; a second failure in a row then closes it for 2 s, then 4 s, and so on, never more than 5 minutes."""

    def __init__(self, first_s: float = BACKOFF_FIRST_S, cap_s: float = BACKOFF_CAP_S):
        self.first_s, self.cap_s, self.failures, self.until = first_s, cap_s, 0, None

    def open(self, now: datetime) -> bool:
        """True while the API must not be called."""
        return self.until is not None and now < self.until

    def failure(self, now: datetime) -> float:
        wait = min(self.cap_s, self.first_s * 2 ** self.failures)
        self.failures += 1
        self.until = now + timedelta(seconds=wait)
        return wait

    def success(self) -> None:
        self.failures, self.until = 0, None


class FeatureServer:
    """One per serving process. `fetch` is the one call a model makes at prediction time."""

    def __init__(self, conn: psycopg.Connection, connect: Callable[[], psycopg.Connection],
                 fetch_year: Callable[[int], list] = H.fetch_year, clock: Callable[[], datetime] = utcnow,
                 ttl_s: float = TTL_S, budget_s: float = BUDGET_S):
        self.conn, self.connect, self.fetch_year, self.clock = conn, connect, fetch_year, clock
        self.ttl_s, self.budget_s = ttl_s, budget_s
        self._mem: dict[str, tuple[datetime, object]] = {}     # key -> (fetched_at, payload), latest fetch
        self._inflight: dict[str, object] = {}
        self._lock = threading.Lock()
        self._pool = ThreadPoolExecutor(max_workers=4, thread_name_prefix="feature-api")
        self.refresh_errors = 0
        self.backoff = Backoff()
        self._stop = threading.Event()
        self._warmer: threading.Thread | None = None

    def close(self, wait: bool = False):
        self._stop.set()
        self._pool.shutdown(wait=wait, cancel_futures=True)

    def warm(self, years=None) -> dict:
        """Fill the cache before calls need it: fetch each year (waiting up to WARM_TIMEOUT_S, not the call budget);
        where the API fails, load the latest payload on file. Returns per year where its value came from."""
        today = self.clock().date()
        out = {}
        for y in years or range(today.year - 1, today.year + 2):
            k = H.key(y)
            for f in self._start([y]).values():
                try:
                    f.result(timeout=WARM_TIMEOUT_S)
                except (FutureTimeout, Exception):
                    pass
            with self._lock:
                hit = self._mem.get(k)
            if hit and (self.clock() - hit[0]).total_seconds() < self.ttl_s:
                out[y] = "api"
                continue
            with self.connect() as c:                  # its own connection: warm-up also runs on the schedule thread
                row = latest_snapshot(c, k, self.clock())
            with self._lock:
                if row and (k not in self._mem or self._mem[k][0] < row[0]):
                    self._mem[k] = (row[0], row[1])
            out[y] = "on_file" if row else "none"
        return out

    def start(self, years=None, every_s: float = WARM_EVERY_S) -> dict:
        """Warm the cache now, before the first call, then again every `every_s` on a background schedule."""
        first = self.warm(years)

        def loop():
            while not self._stop.wait(every_s):
                try:
                    self.warm(years)
                except Exception:                    # a failed warm-up must not end the schedule
                    pass

        self._warmer = threading.Thread(target=loop, name="feature-warm", daemon=True)
        self._warmer.start()
        return first

    def _refresh(self, year: int):
        """Background: fetch one year, stamp it with the time it arrived, keep it in memory and on file."""
        k = H.key(year)
        try:
            payload = self.fetch_year(year)
            at = self.clock()
            with self.connect() as c:
                c.autocommit = True
                save_snapshot(c, k, payload, at)
            with self._lock:
                self._mem[k] = (at, payload)
                self.backoff.success()
            return payload
        except Exception:
            with self._lock:
                self.refresh_errors += 1
                self.backoff.failure(self.clock())
            raise
        finally:
            with self._lock:
                self._inflight.pop(k, None)

    def _start(self, years: list[int]) -> dict:
        """Start a refresh for each year not fresh in memory; return the futures this call may wait for."""
        mine, now = {}, self.clock()
        with self._lock:
            if self.backoff.open(now):                 # the API failed recently: serve what we have, do not call it
                return mine
            for y in years:
                k = H.key(y)
                hit = self._mem.get(k)
                if hit and (now - hit[0]).total_seconds() < self.ttl_s:
                    continue
                if k not in self._inflight:          # one refresh per year; nobody waits for someone else's
                    self._inflight[k] = mine[k] = self._pool.submit(self._refresh, y)
        return mine

    def _resolve(self, years: list[int], futures: dict, deadline: float):
        for f in futures.values():
            try:
                f.result(timeout=max(0.0, deadline - time.perf_counter()))
            except (FutureTimeout, Exception):
                pass
        as_of = self.clock()
        payloads, status, ages = [], "fresh", []
        for y in years:
            k = H.key(y)
            with self._lock:
                hit = self._mem.get(k)
            if hit and hit[0] <= as_of:
                age = (as_of - hit[0]).total_seconds()
                payload, backfilled = hit[1], False
            else:
                # Not in memory (a new process) or not refreshed: what training would read for this moment.
                payload, backfilled = snapshot_as_of(self.conn, k, as_of)
                age = None
            if payload is None:
                return None, "missing", None, as_of
            if backfilled:
                status = "backfilled"
            elif age is None or age >= self.ttl_s:
                status = "stale" if status == "fresh" else status
            ages.append(age)
            payloads.append(payload)
        known = [a for a in ages if a is not None]
        return payloads, status, (max(known) if known else None), as_of

    def fetch(self, view: str, entity_id: int, day: date | None = None) -> dict:
        """Warehouse + live stream + API in one call. Never raises because of the API, never waits past budget."""
        t0 = time.perf_counter()
        deadline = t0 + self.budget_s
        day = day or self.clock().date()
        years = H.years_for(day)
        futures = self._start(years)                     # the API runs while Postgres is read
        if view == "forecast":
            state = _store(self.conn, entity_id)
            wh = warehouse_forecast(self.conn, entity_id, day)
            live, valid = _live_row(self.conn, entity_id, day)
            live_values, live_valid = _prefixed(live), valid
        elif view == "cashapp":
            state = None
            wh = warehouse_cashapp(self.conn, entity_id, day)
            rows = [_live_row(self.conn, s, day) for s in _partner_stores(self.conn, entity_id)]
            live_values = _sum_live([r[0] for r in rows])
            live_valid = min((r[1] for r in rows if r[1] is not None), default=None)
        else:
            raise ValueError(view)
        t_pg = time.perf_counter()
        payloads, status, age, as_of = self._resolve(years, futures, deadline)
        values = {**wh, **live_values, **_api_values(view, payloads, state, day)}
        return {"view": view, "id": entity_id, "day": day, "as_of": as_of, "values": values,
                "api": status, "api_age_s": age, "live_valid_day": live_valid,
                "seconds": {"postgres": round(t_pg - t0, 6), "total": round(time.perf_counter() - t0, 6)}}
