"""Decision 153, measured once after the code is frozen.

    make on-demand-latency    # writes reports/on-demand-latency-1.0.0.json (a copy of the database; the original is read)
    make on-demand-forecast   # writes reports/on-demand-forecast-1.0.0.json (gbm-1.3.0 vs gbm-1.2.0, scored once)

Latency example: `fetch("forecast", 3, day=2015-11-02)` reads the warehouse and the live tables for store CA_3 and the
holidays for 2015 and 2016 from the in-memory cache: about a few milliseconds. With the API hanging and the cache
expired, the same call serves the saved holidays, marked stale, after waiting at most 250 ms.
"""

from __future__ import annotations

import http.server
import json
import random
import socket
import statistics
import sys
import threading
import time
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import numpy as np  # noqa: E402
import psycopg  # noqa: E402

from cpgos import bench, db  # noqa: E402
from cpgos.features import holidays as H  # noqa: E402
from cpgos.features import ondemand as OD  # noqa: E402
from cpgos.stream import features as F  # noqa: E402

VERSION = "on-demand-1.0.0"
LATENCY_REPORT = ROOT / "reports" / "on-demand-latency-1.0.0.json"
FIXES_REPORT = ROOT / "reports" / "on-demand-latency-1.1.0.json"     # decision 154: backoff and warm-up
FORECAST_REPORT = ROOT / "reports" / "on-demand-forecast-1.0.0.json"
COPY = "cpgos_od_153"
SEED = 153
FIRST_DAY, LAST_DAY = date(2014, 6, 1), date(2016, 5, 31)
N_NORMAL, N_FAULT = 2000, 500
BUDGET_S, FAULT_P95_LIMIT_S = 0.25, 0.35


# ---- the database copy (as in scripts/live_features_run.py) ----------------------------------------------------

def admin_url() -> str:
    return psycopg.conninfo.make_conninfo(db.database_url(), dbname="postgres")


def copy_url() -> str:
    return psycopg.conninfo.make_conninfo(db.database_url(), dbname=COPY)


def make_copy() -> None:
    source = psycopg.conninfo.conninfo_to_dict(db.database_url())["dbname"]
    with psycopg.connect(admin_url(), autocommit=True) as a:
        a.execute(f'DROP DATABASE IF EXISTS "{COPY}" WITH (FORCE)')
        a.execute(f'CREATE DATABASE "{COPY}" TEMPLATE "{source}"')
    with psycopg.connect(db.database_url()) as c:
        cols = ("store_id", "sku_id", "week_start", "units", "dataset_version_id")
        rows = [dict(zip(cols, r)) for r in c.execute(f"SELECT {', '.join(cols)} FROM retailer_pos_week")]
    rows.sort(key=lambda r: (F.known_on(r["week_start"]), r["store_id"], r["sku_id"]))
    with psycopg.connect(copy_url(), autocommit=True) as c:
        c.execute("TRUNCATE feature_stream_receipt, store_feature_live, store_feature_history, external_feature_snapshot")
        c.execute("TRUNCATE evidence.pos_week")
        c.execute("DELETE FROM retailer_pos_week")
        events = []
        for n, r in enumerate(rows):
            _, value = F.encode(r)
            events.append(F.decode("pos-live", 0, n, 0, value))
        for i in range(0, len(events), 500):                        # the decision 151 consumer, without a broker
            F.apply(c, events[i:i + 500])
    print(f"copy {COPY}: {len(rows)} POS events applied", flush=True)


def drop_copy() -> None:
    with psycopg.connect(admin_url(), autocommit=True) as a:
        a.execute(f'DROP DATABASE IF EXISTS "{COPY}" WITH (FORCE)')


# ---- stand-ins for a slow and a dead API -----------------------------------------------------------------------

def slow_server(payloads: dict[int, list]) -> tuple[str, http.server.ThreadingHTTPServer]:
    class Slow(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            time.sleep(5)
            year = int(self.path.rstrip("/").split("/")[-2])
            body = json.dumps(payloads.get(year, [])).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *a):
            pass

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Slow)
    srv.daemon_threads = True
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return f"http://127.0.0.1:{srv.server_address[1]}/api/v3/PublicHolidays/{{year}}/US", srv


def dead_url() -> str:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()                                                       # nothing listens: connection refused
    return f"http://127.0.0.1:{port}/api/v3/PublicHolidays/{{year}}/US"


# ---- latency ---------------------------------------------------------------------------------------------------

def _summary(xs: list[float]) -> dict:
    xs = sorted(xs)
    q = lambda p: xs[min(len(xs) - 1, int(round(p * (len(xs) - 1))))]  # noqa: E731
    return {"calls": len(xs), "p50_ms": round(q(0.50) * 1000, 2), "p95_ms": round(q(0.95) * 1000, 2),
            "max_ms": round(xs[-1] * 1000, 2), "mean_ms": round(statistics.mean(xs) * 1000, 2)}


def _requests(conn, n: int, rng: random.Random) -> list[tuple[str, int, date]]:
    stores = [r[0] for r in conn.execute("SELECT DISTINCT store_id FROM retailer_pos_week ORDER BY 1")]
    partners = [r[0] for r in conn.execute("SELECT partner_id FROM trading_partner ORDER BY 1")]
    span = (LAST_DAY - FIRST_DAY).days
    out = []
    for i in range(n):
        view = "forecast" if i % 2 == 0 else "cashapp"
        out.append((view, rng.choice(stores if view == "forecast" else partners),
                    FIRST_DAY + timedelta(days=rng.randint(0, span))))
    return out


def _run(server: OD.FeatureServer, reqs) -> tuple[list[float], dict]:
    took, statuses = [], {}
    for view, x, d in reqs:
        r = server.fetch(view, x, day=d)
        took.append(r["seconds"]["total"])
        statuses[r["api"]] = statuses.get(r["api"], 0) + 1
    return took, statuses


def cmd_latency() -> int:
    if LATENCY_REPORT.exists():
        print(f"already measured ({LATENCY_REPORT.relative_to(ROOT)}); decision 153 measures once")
        return 0
    quiet = bench.wait_until_quiet()
    make_copy()
    url = copy_url()
    out = {"version": VERSION, "budget_ms": BUDGET_S * 1000, "machine": {"waited": quiet}}
    try:
        with psycopg.connect(url, autocommit=True) as conn, bench.CpuSampler() as cpu:
            connect = lambda: psycopg.connect(url)  # noqa: E731
            rng = random.Random(SEED)
            # (d) cold: empty cache and nothing on file, the real public API.
            cold = {}
            for view, x, d in (("forecast", 1, date(2015, 11, 2)), ("cashapp", 11, date(2015, 11, 2))):
                srv = OD.FeatureServer(conn, connect)
                r = srv.fetch(view, x, day=d)
                cold[view] = {"ms": round(r["seconds"]["total"] * 1000, 2), "api": r["api"],
                              "postgres_ms": round(r["seconds"]["postgres"] * 1000, 2)}
                srv.close(wait=True)                                  # let the refresh land and be saved
                conn.execute("DELETE FROM external_feature_snapshot")  # the next view is cold too
            out["d_cold_real_api"] = cold
            # Warm every year the requests need, once each, from the real API (polite: 4 requests in all).
            warm = OD.FeatureServer(conn, connect)
            for y in range(FIRST_DAY.year - 1, LAST_DAY.year + 2):
                warm._refresh(y)
            payloads = {y: OD.snapshot_as_of(conn, H.key(y), OD.utcnow())[0]       # what the slow stand-in answers
                        for y in range(FIRST_DAY.year - 1, LAST_DAY.year + 2)}
            # (a) normal: cache warm.
            reqs = _requests(conn, N_NORMAL, rng)
            took, st = _run(warm, reqs)
            out["a_normal_cache_warm"] = {**_summary(took), "api": st,
                                          "by_view": {v: _summary([t for t, q in zip(took, reqs) if q[0] == v])
                                                      for v in OD.VIEWS}}
            warm.close()
            # (b) slow and (c) down: the cache is always expired (TTL 0), so every call wants a refresh.
            s_url, s_srv = slow_server(payloads)
            for name, fetch in (("b_api_slow_5s", lambda y: H.fetch_year(y, url=s_url, timeout=10)),
                                ("c_api_down", lambda y: H.fetch_year(y, url=dead_url()))):
                srv = OD.FeatureServer(conn, connect, fetch_year=fetch, ttl_s=0, budget_s=BUDGET_S)
                took, st = _run(srv, _requests(conn, N_FAULT, rng))
                s = _summary(took)
                out[name] = {**s, "api": st, "refresh_errors": srv.refresh_errors,
                             "passed": set(st) == {"stale"} and s["p95_ms"] < FAULT_P95_LIMIT_S * 1000}
                srv.close()
            s_srv.shutdown()
        out["machine"].update(cpu.report())
        out["machine"]["docker"] = bench.docker_context()
    finally:
        drop_copy()
    LATENCY_REPORT.parent.mkdir(exist_ok=True)
    LATENCY_REPORT.write_text(json.dumps(out, indent=1, default=str))
    print(json.dumps(out, indent=1, default=str))
    return 0


def cmd_fixes() -> int:
    """Decision 154, measured once: failed API calls per 500 calls with the API down (614 before), and the first
    call of a new process after warm-up from the real API with nothing on file."""
    if FIXES_REPORT.exists():
        print(f"already measured ({FIXES_REPORT.relative_to(ROOT)}); decision 154 measures once")
        return 0
    quiet = bench.wait_until_quiet()
    make_copy()
    url = copy_url()
    out = {"version": "on-demand-1.1.0", "before": {"report": LATENCY_REPORT.name,
                                                    "c_api_down_failed_api_calls_per_500": 614},
           "machine": {"waited": quiet}}
    try:
        with psycopg.connect(url, autocommit=True) as conn, bench.CpuSampler() as cpu:
            connect = lambda: psycopg.connect(url)  # noqa: E731
            # Cold start with warm-up: nothing in memory, nothing on file, the real public API.
            cold = {}
            for view, x, d in (("forecast", 1, date(2015, 11, 2)), ("cashapp", 11, date(2015, 11, 2))):
                conn.execute("DELETE FROM external_feature_snapshot")
                srv = OD.FeatureServer(conn, connect)
                t = time.perf_counter()
                warmed = srv.start(years=range(2014, 2018))
                warm_s = time.perf_counter() - t
                r = srv.fetch(view, x, day=d)
                cold[view] = {"warm_up_s": round(warm_s, 3), "warm_up": warmed, "first_call_ms":
                              round(r["seconds"]["total"] * 1000, 2), "api": r["api"]}
                srv.close(wait=True)
            out["d_cold_after_warm_up_real_api"] = cold
            # (c) API down, cache expired (TTL 0), 500 calls, as in decision 153.
            rng = random.Random(SEED)
            _requests(conn, N_NORMAL, rng)                                  # same draws as before for (a)
            srv = OD.FeatureServer(conn, connect, fetch_year=lambda y: H.fetch_year(y, url=dead_url()),
                                   ttl_s=0, budget_s=BUDGET_S)
            t = time.perf_counter()
            took, st = _run(srv, _requests(conn, N_FAULT, rng))
            wall = time.perf_counter() - t
            srv.close()
            s = _summary(took)
            out["c_api_down"] = {**s, "api": st, "failed_api_calls": srv.refresh_errors, "wall_s": round(wall, 2),
                                 "passed": set(st) == {"stale"} and s["p95_ms"] < FAULT_P95_LIMIT_S * 1000}
        out["machine"].update(cpu.report())
        out["machine"]["docker"] = bench.docker_context()
    finally:
        drop_copy()
    FIXES_REPORT.write_text(json.dumps(out, indent=1, default=str))
    print(json.dumps(out, indent=1, default=str))
    return 0


# ---- does the API feature improve the forecast? ----------------------------------------------------------------

def _holiday_payloads(years: range) -> list:
    """The API's answer for every year, from what is on file (fetched once into the project database if missing)."""
    with db.connect() as c:
        c.autocommit = True
        out = []
        for y in years:
            p, _ = OD.snapshot_as_of(c, H.key(y), OD.utcnow())
            if p is None:
                p = H.fetch_year(y)
                OD.save_snapshot(c, H.key(y), p, OD.utcnow())
            out.append(p)
    return out


def _holiday_error(actual, fc, train, hol) -> np.ndarray:
    """Per series: mean absolute error over the horizon's holiday weeks, over the series' mean absolute week-to-week
    change. NaN where the horizon has no holiday week with sales observed."""
    with np.errstate(invalid="ignore", divide="ignore"):
        s = np.nanmean(np.abs(np.diff(train, axis=1)), axis=1)
        e = np.where((hol > 0) & ~np.isnan(actual), np.abs(actual - fc), np.nan)
        out = np.nanmean(e, axis=1) / s
    out[~np.isfinite(out)] = np.nan
    return out


def cmd_forecast() -> int:
    from cpgos.forecast import compare, data, gbm, metrics
    if FORECAST_REPORT.exists():
        print(f"already scored ({FORECAST_REPORT.relative_to(ROOT)}); decision 153 scores once")
        return 0
    t0 = time.time()
    quiet = bench.wait_until_quiet()
    full = data.load()
    weeks_plus = full.weeks + [full.weeks[-1] + timedelta(weeks=1)]           # the week after, known in advance
    payloads = _holiday_payloads(range(full.weeks[0].year, full.weeks[-1].year + 1))
    full.holidays = H.weekly_matrix(payloads, weeks_plus, full.store)
    out = {"version": VERSION, "candidate": gbm.API_VERSION, "baseline": gbm.VERSION, "machine": {"waited": quiet}}

    def pair(w, o):
        hist = w.upto(o)
        base, cand = gbm.lgbm(hist, o), gbm.lgbm(hist, o, with_api=True)
        train, actual = w.units[:, :o], w.units[:, o:o + data.HORIZON]
        wts, cls, sc = metrics.weights(train, w.price[:, :o]), metrics.demand_class(train), metrics.scale(train)
        hol = full.holidays[:, o:o + data.HORIZON]
        return {"weeks": [str(w.weeks[o]), str(w.weeks[o] + timedelta(weeks=data.HORIZON - 1))],
                "series_weeks_with_a_holiday": int((hol > 0).sum()),
                "baseline": metrics.summary(actual, base, train, wts, cls),
                "candidate": metrics.summary(actual, cand, train, wts, cls),
                "paired_candidate_minus_baseline": compare.paired_bootstrap(metrics.rmsse(actual, cand, sc),
                                                                             metrics.rmsse(actual, base, sc), wts)
                }, (_holiday_error(actual, cand, train, hol), _holiday_error(actual, base, train, hol), wts)

    with bench.CpuSampler() as cpu:
        o = full.test_start
        primary, _ = pair(full, o)
        out["primary_test"] = primary
        print("primary", json.dumps(primary["paired_candidate_minus_baseline"]), flush=True)
        dev = full.upto(full.test_start)
        dev.holidays = full.holidays
        origins = [full.test_start - data.HORIZON * k for k in range(data.DEV_ORIGINS, 0, -1)]
        out["secondary_origins"], pooled = [], ([], [], [])
        for d in origins:
            r, (hc, hb, hw) = pair(dev, d)
            out["secondary_origins"].append(r)
            for acc, v in zip(pooled, (hc, hb, hw)):
                acc.append(v)
            print("origin", r["weeks"][0], json.dumps(r["paired_candidate_minus_baseline"]), flush=True)
        hc, hb, hw = (np.concatenate(x) for x in pooled)
        ok = ~np.isnan(hc) & ~np.isnan(hb)
        out["secondary_holiday_weeks_pooled"] = {
            "series_origin_pairs": int(ok.sum()),
            "candidate": round(compare.weighted(hc[ok], hw[ok]), 4), "baseline": round(compare.weighted(hb[ok], hw[ok]), 4),
            "paired_candidate_minus_baseline": compare.paired_bootstrap(hc, hb, hw)}
    p = out["primary_test"]["paired_candidate_minus_baseline"]["ci95"]
    s = out["secondary_holiday_weeks_pooled"]["paired_candidate_minus_baseline"]["ci95"]
    primary_ok, holiday_ok = p[0] <= 0, s[1] < 0
    out["rule"] = {"primary_interval_includes_zero_or_below": primary_ok, "holiday_weeks_interval_below_zero": holiday_ok,
                   "api_feature_improves_forecast": primary_ok and holiday_ok,
                   "ships": gbm.API_VERSION if primary_ok and holiday_ok else gbm.VERSION}
    out["machine"].update(cpu.report())
    out["seconds"] = round(time.time() - t0)
    FORECAST_REPORT.parent.mkdir(exist_ok=True)
    FORECAST_REPORT.write_text(json.dumps(out, indent=1, default=float))
    print(json.dumps(out["rule"], indent=1))
    print(f"saved {FORECAST_REPORT.relative_to(ROOT)}  {out['seconds']}s")
    return 0


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    commands = {"latency": cmd_latency, "forecast": cmd_forecast, "fixes": cmd_fixes}
    if cmd not in commands:
        sys.exit("usage: on_demand_run.py latency|forecast|fixes")
    sys.exit(commands[cmd]())
