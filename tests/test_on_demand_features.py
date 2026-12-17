"""On-demand features from three sources in one call vs the training read "as of" the same moment (decisions.md 153).

No network and no broker: the API is a fake that can answer, change its answer, hang or refuse; POS events go
straight to the stream consumer's apply step in the order weeks become known, as in tests/test_live_features.py.
"""
from __future__ import annotations

import random
import time
from datetime import date, datetime, timedelta, timezone

import numpy as np
import psycopg
import pytest

from cpgos.features import holidays as H
from cpgos.features import ondemand as OD
from cpgos.stream import features as F

FIRST_MONDAY = date(2016, 1, 4)
WEEKS = 10


def _h(d, name, glob=True, counties=None, types=("Public", "Bank")):
    return {"date": d, "name": name, "global": glob, "counties": counties, "types": list(types)}


PAYLOADS = {
    2015: [_h("2015-12-25", "Christmas Day")],
    2016: [_h("2016-01-01", "New Year's Day"), _h("2016-01-18", "Martin Luther King, Jr. Day"),
           _h("2016-02-12", "Lincoln's Birthday", False, ["US-CA"], ("Observance",)),
           _h("2016-02-15", "Presidents Day"),
           _h("2016-03-25", "Good Friday", False, ["US-TX"], ("Optional",)),
           _h("2016-03-31", "Cesar Chavez Day", False, ["US-CA"], ("Public",))],
    2017: [_h("2017-01-02", "New Year's Day")],
}


class FakeApi:
    """mode: 'ok' answers, 'down' refuses, 'slow' answers after 5 s. `version` 2 adds a holiday to 2016."""

    def __init__(self, slow_s: float = 5.0):
        self.mode, self.version, self.calls, self.slow_s = "ok", 1, 0, slow_s

    def __call__(self, year: int) -> list:
        self.calls += 1
        if self.mode == "down":
            raise ConnectionError("refused")
        if self.mode == "slow":
            time.sleep(self.slow_s)
        rows = list(PAYLOADS.get(year, []))
        if self.version == 2 and year == 2016:
            rows.append(_h("2016-02-29", "Leap Day (added later)", False, ["US-WI"], ("Public",)))
        return rows


class Clock:
    def __init__(self, at: datetime):
        self.at = at

    def __call__(self) -> datetime:
        return self.at


def noon(d: date) -> datetime:
    return datetime(d.year, d.month, d.day, 12, tzinfo=timezone.utc)


@pytest.fixture
def world(conn, db_url):
    """2 stores (CA, TX) of one retailer with warehouse sales, POS rows to stream, and a second partner with cash."""
    retailer = conn.execute("INSERT INTO trading_partner (name, partner_type) VALUES ('Retailer 01', 'retailer') "
                            "RETURNING partner_id").fetchone()[0]
    payer = conn.execute("INSERT INTO trading_partner (name, partner_type) VALUES ('Distributor 01', 'distributor') "
                         "RETURNING partner_id").fetchone()[0]
    stores = [conn.execute("INSERT INTO store (partner_id, external_code, region) VALUES (%s, %s, %s) "
                           "RETURNING store_id", (retailer, code, code[:2])).fetchone()[0] for code in ("CA_1", "TX_1")]
    skus = [conn.execute("INSERT INTO product (sku_code) VALUES (%s) RETURNING sku_id", (f"SKU-{i}",)).fetchone()[0]
            for i in (1, 2, 3)]
    dv = conn.execute("""INSERT INTO dataset_version (dataset_key, file_name, sha256, license, data_origin)
                         VALUES ('od-test', 'pos.csv', 'x', 'test', 'real_anchored_generated')
                         RETURNING dataset_version_id""").fetchone()[0]
    rng = random.Random(153)
    first_saturday = FIRST_MONDAY - timedelta(days=2) - timedelta(weeks=56)
    for w in range(WEEKS + 56):                                   # warehouse: a year and more of Saturday weeks
        for s in stores:
            for k in skus:
                conn.execute("""INSERT INTO sales_observation (obs_date, granularity, sku_id, store_id, units,
                                dataset_version_id) VALUES (%s, 'week', %s, %s, %s, %s)""",
                             (first_saturday + timedelta(weeks=w), k, s, rng.randint(0, 90), dv))
    brand = conn.execute("INSERT INTO brand (name) VALUES ('Brand 01') RETURNING brand_id").fetchone()[0]
    for n in range(12):
        d = FIRST_MONDAY - timedelta(days=60) + timedelta(days=9 * n)
        conn.execute("""INSERT INTO invoice (invoice_number, brand_id, partner_id, invoice_date, total_amount)
                        VALUES (%s, %s, %s, %s, %s)""", (f"INV-{n}", brand, payer, d, 100 + 10 * n))
        conn.execute("""INSERT INTO payment (partner_id, payment_reference, payment_date, amount)
                        VALUES (%s, %s, %s, %s)""", (payer, f"ACH-{n}", d + timedelta(days=20), 100 + 10 * n))
    rows = []
    for w in range(WEEKS):
        for s in stores:
            for k in skus:
                rows.append({"store_id": s, "sku_id": k, "week_start": FIRST_MONDAY + timedelta(weeks=w),
                             "units": rng.randint(0, 300), "dataset_version_id": dv})
    rows.sort(key=lambda r: (F.known_on(r["week_start"]), r["store_id"], r["sku_id"]))
    return conn, db_url, stores, [retailer, payer], rows


def events_for(rows):
    out = []
    for n, r in enumerate(rows):
        _, value = F.encode(r)
        out.append(F.decode("pos-live", r["store_id"] % 2, n, 1_700_000_000_000 + n, value))
    return out


def server(conn, db_url, api, clock, **kw):
    return OD.FeatureServer(conn, lambda: psycopg.connect(db_url), fetch_year=api, clock=clock, **kw)


def test_served_values_equal_the_training_read_at_the_same_moment_every_day(world):
    conn, db_url, stores, partners, rows = world
    api, clock = FakeApi(), Clock(noon(FIRST_MONDAY))
    srv = server(conn, db_url, api, clock, ttl_s=3 * 86400)
    events = events_for(rows)
    days = [FIRST_MONDAY + timedelta(days=d) for d in range(WEEKS * 7 + 12)]
    compared, statuses, i = 0, set(), 0
    try:
        for d in days:
            clock.at = noon(d)
            api.mode = "down" if d.day % 5 in (1, 2) else "ok"       # some days the API refuses
            api.version = 2 if d >= date(2016, 2, 20) else 1           # and from one day it answers differently
            j = i
            while j < len(events) and F.known_on(events[j].week_start) <= d:
                j += 1
            F.apply(conn, events[i:j])                                 # the stream has caught up to the day
            i = j
            for view, ids in (("forecast", stores), ("cashapp", partners)):
                for x in ids:
                    served = srv.fetch(view, x, day=d)
                    trained = OD.training_read(conn, view, x, d, served["as_of"])
                    assert served["values"] == trained["values"], (view, x, d, served["api"])
                    statuses.add(served["api"])
                    compared += 1
    finally:
        srv.close()
    assert compared == len(days) * 4
    assert {"fresh", "stale"} <= statuses                             # both paths were exercised
    v2 = conn.execute("SELECT count(*) FROM external_feature_snapshot WHERE key = 'US-2016'").fetchone()[0]
    assert v2 == 2                                                     # the changed answer was kept as a new payload


def test_a_payload_fetched_later_does_not_change_an_earlier_training_read(world):
    conn, _, stores, _, _ = world
    day = date(2016, 3, 20)
    t1, t_read, t2 = noon(day), noon(day) + timedelta(hours=3), noon(day) + timedelta(days=1)
    for y in (2016, 2017):
        OD.save_snapshot(conn, H.key(y), FakeApi()(y), t1)
    before = OD.training_read(conn, "forecast", stores[0], day, t_read)
    changed = [*PAYLOADS[2016], _h("2016-03-29", "Added later", False, ["US-CA"], ("Public",))]
    OD.save_snapshot(conn, H.key(2016), changed, t2)
    assert OD.training_read(conn, "forecast", stores[0], day, t_read) == before
    after = OD.training_read(conn, "forecast", stores[0], day, t2)
    assert after["values"]["holidays_week_2"] == before["values"]["holidays_week_2"] + 1   # the week of 03-28
    assert before["values"]["holidays_week_2"] == 1                                     # Cesar Chavez Day, CA


@pytest.mark.parametrize("mode", ["slow", "down"])
def test_a_slow_or_down_api_serves_the_last_saved_value_marked_stale_within_budget(world, mode):
    conn, db_url, stores, partners, _ = world
    api, clock = FakeApi(), Clock(noon(date(2016, 2, 1)))
    srv = server(conn, db_url, api, clock, ttl_s=3600, budget_s=0.25)
    try:
        first = srv.fetch("forecast", stores[0], day=date(2016, 2, 1))
        assert first["api"] == "fresh"
        clock.at += timedelta(hours=2)                                  # past the TTL
        api.mode = mode
        for view, x in (("forecast", stores[0]), ("cashapp", partners[1]), ("forecast", stores[1])):
            t = time.perf_counter()
            r = srv.fetch(view, x, day=date(2016, 2, 1))
            took = time.perf_counter() - t
            assert r["api"] == "stale" and r["api_age_s"] == pytest.approx(7200)
            assert took < 0.25 + r["seconds"]["postgres"] + 0.1
            assert r["values"] == OD.training_read(conn, view, x, date(2016, 2, 1), r["as_of"])["values"]
            assert all(v is not None for k, v in r["values"].items() if k.startswith(("holidays", "bank", "next")))
    finally:
        srv.close()


def test_an_api_never_reached_leaves_its_fields_empty_and_does_not_block(world):
    conn, db_url, stores, _, _ = world
    api = FakeApi()
    api.mode = "down"
    srv = server(conn, db_url, api, Clock(noon(date(2016, 2, 1))))
    try:
        t = time.perf_counter()
        r = srv.fetch("forecast", stores[0], day=date(2016, 2, 1))
        assert time.perf_counter() - t < 0.25 + r["seconds"]["postgres"] + 0.1
    finally:
        srv.close()
    assert r["api"] == "missing" and r["values"]["holidays_week_1"] is None
    assert r["values"]["wh_last_week"] is not None                     # the other two sources still answer


def test_no_future_warehouse_or_pos_data_reaches_the_training_read(world):
    conn, _, stores, partners, rows = world
    F.apply(conn, events_for(rows))
    for y in (2015, 2016, 2017):
        OD.save_snapshot(conn, H.key(y), FakeApi()(y), noon(FIRST_MONDAY))
    rng = random.Random(153)
    for _ in range(30):
        day = FIRST_MONDAY + timedelta(days=rng.randint(0, WEEKS * 7))
        view, x = rng.choice([("forecast", stores[0]), ("forecast", stores[1]), ("cashapp", partners[0]),
                              ("cashapp", partners[1])])
        as_of = noon(day) + timedelta(days=30)
        before = OD.training_read(conn, view, x, day, as_of)
        with conn.transaction(force_rollback=True):
            conn.execute("UPDATE sales_observation SET units = units * 1000 + 1 WHERE obs_date + 9 > %s", (day,))
            conn.execute("UPDATE retailer_pos_week SET units = units * 1000 + 1 WHERE week_start + 9 > %s", (day,))
            conn.execute("UPDATE payment SET amount = amount * 1000 + 1 WHERE payment_date > %s", (day,))
            conn.execute("UPDATE invoice SET total_amount = total_amount * 1000 + 1 WHERE invoice_date > %s", (day,))
            assert OD.training_read(conn, view, x, day, as_of) == before, (view, x, day)


def test_the_served_holiday_vector_is_what_the_forecaster_reads():
    payloads = [PAYLOADS[2016], PAYLOADS[2017]]
    weeks = [date(2016, 1, 4) + timedelta(weeks=k) for k in range(30)]
    m = H.weekly_matrix(payloads, weeks, np.array(["CA_1", "TX_2", "WI_3"]))
    day = date(2016, 3, 16)                                             # a Wednesday; the next Monday is 03-21
    first = weeks.index(date(2016, 3, 21))
    for row, state in enumerate(("CA", "TX", "WI")):
        served = H.forecast_features(payloads, state, day)
        assert [served[f"holidays_week_{h}"] for h in range(1, 9)] == m[row, first:first + 8].tolist()
    assert m[0, weeks.index(date(2016, 3, 28))] == 1 and m[1, weeks.index(date(2016, 3, 28))] == 0  # CA only
    assert m[1, weeks.index(date(2016, 3, 21))] == 0                    # TX Good Friday is Optional, not Public


def test_bank_days_and_next_business_day():
    f = H.cashapp_features([PAYLOADS[2016]], date(2016, 1, 15))          # a Friday before MLK Day
    assert f == {"bank_holidays_past_7d": 0, "bank_holidays_next_7d": 1, "next_business_day": date(2016, 1, 19)}


def test_gbm_holiday_features_are_opt_in_and_never_change_the_shipped_model():
    from cpgos.forecast import gbm
    from tests.test_forecast import _toy_weekly
    w = _toy_weekly()
    base = gbm.features(w, 100)
    assert base.shape[1] == len(gbm.FEATURES)
    with pytest.raises(ValueError):
        gbm.features(w, 100, with_api=True)
    w.holidays = np.zeros_like(w.units, dtype=np.float32)
    w.holidays[:, 101] = 1
    x = gbm.features(w, 100, with_api=True)
    assert np.array_equal(np.nan_to_num(x[:, :len(gbm.FEATURES)], nan=-7), np.nan_to_num(base, nan=-7))
    h = x[:, len(gbm.FEATURES):].reshape(w.units.shape[0], 8, 3)
    assert h[0, 1].tolist() == [1, 0, 0] and h[0, 0].tolist() == [0, 0, 1] and h[0, 2].tolist() == [0, 1, 0]


def test_cash_matches_carry_the_features_as_context_and_decide_the_same(conn, db_url):
    from cpgos.finance import cashapp
    from tests.test_shortpay_doubledip import _world
    _world(conn)
    plain = cashapp.match_all(conn, "full")
    srv = server(conn, db_url, FakeApi(), Clock(noon(date(2016, 6, 1))))
    try:
        with_ctx = cashapp.match_all(conn, "full", features=srv)
    finally:
        srv.close()
    assert plain and [(m.remittance_line_id, m.invoice_id, m.decision) for m in plain] == \
        [(m.remittance_line_id, m.invoice_id, m.decision) for m in with_ctx]
    ctx = with_ctx[0].explanation["context"]
    assert set(ctx["values"]) >= {"payments_90d", "live_units_4wk", "bank_holidays_next_7d", "next_business_day"}
    cashapp.apply(conn, with_ctx[:1])                                   # the context is stored as JSON


# ---- decision 154: backoff for a down API, warm-up at start ---------------------------------------------------

def test_a_down_api_is_retried_with_growing_waits_not_on_every_call(world):
    conn, db_url, stores, _, _ = world
    t0 = noon(date(2016, 2, 1))
    for y in (2015, 2016, 2017):
        OD.save_snapshot(conn, H.key(y), FakeApi()(y), t0 - timedelta(days=2))
    api, clock = FakeApi(), Clock(t0)
    api.mode = "down"
    srv = server(conn, db_url, api, clock, ttl_s=0)
    try:
        for i in range(500):                                          # 500 calls over 5 s of clock time
            clock.at = t0 + timedelta(milliseconds=10 * i)
            r = srv.fetch("forecast", stores[0], day=date(2016, 2, 1))
            assert r["api"] == "stale" and r["values"]["holidays_week_1"] is not None
    finally:
        srv.close()
    assert api.calls <= 4, f"{api.calls} API calls in 500 feature calls"   # tries at 0, 1 and 3 s


def test_backoff_doubles_from_one_second_to_five_minutes_and_a_success_resets_it():
    b, now = OD.Backoff(), noon(date(2016, 2, 1))
    waits = [b.failure(now) for _ in range(12)]
    assert waits == [1, 2, 4, 8, 16, 32, 64, 128, 256, 300, 300, 300]
    assert b.open(now + timedelta(seconds=299)) and not b.open(now + timedelta(seconds=300))
    b.success()
    assert not b.open(now) and b.failure(now) == 1


def test_after_warm_up_the_first_call_serves_holidays_even_with_an_empty_cache_and_a_slow_api(world):
    conn, db_url, stores, _, _ = world
    api = FakeApi(slow_s=0.6)                                          # slower than the 250 ms call budget
    api.mode = "slow"
    srv = server(conn, db_url, api, Clock(noon(date(2016, 2, 1))))
    try:
        srv.start()
        t = time.perf_counter()
        r = srv.fetch("forecast", stores[0], day=date(2016, 2, 1))
        took = time.perf_counter() - t
    finally:
        srv.close()
    assert r["api"] == "fresh" and r["values"]["holidays_week_2"] == 1     # Presidents Day, week of 02-15
    assert took < 0.25 + r["seconds"]["postgres"] + 0.1


def test_warm_up_runs_again_on_its_daily_schedule(world):
    conn, db_url, _, _, _ = world
    api = FakeApi()
    srv = server(conn, db_url, api, Clock(noon(date(2016, 2, 1))), ttl_s=0)
    try:
        srv.start(every_s=0.05)
        first = api.calls
        deadline = time.time() + 3
        while api.calls < first + 3 and time.time() < deadline:
            time.sleep(0.02)
    finally:
        srv.close()
    assert first == 3 and api.calls >= first + 3                        # 2015, 2016, 2017, then again


def test_warm_up_with_the_api_down_loads_what_is_on_file(world):
    conn, db_url, stores, _, _ = world
    for y in (2015, 2016, 2017):
        OD.save_snapshot(conn, H.key(y), FakeApi()(y), noon(date(2016, 1, 20)))
    api = FakeApi()
    api.mode = "down"
    srv = server(conn, db_url, api, Clock(noon(date(2016, 2, 1))))
    try:
        srv.start()
        calls = api.calls
        r = srv.fetch("forecast", stores[0], day=date(2016, 2, 1))
    finally:
        srv.close()
    assert calls == 1                                                   # the breaker stopped the other two years
    assert api.calls == calls and r["api"] == "stale" and r["values"]["holidays_week_2"] == 1
    assert r["values"] == OD.training_read(conn, "forecast", stores[0], date(2016, 2, 1), r["as_of"])["values"]
