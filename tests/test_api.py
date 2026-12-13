from datetime import date

import psycopg
from psycopg.types.json import Jsonb
import pytest
from fastapi.testclient import TestClient

from cpgos.api.app import app, get_conn
from cpgos.ingest.m5 import load_m5
from cpgos.ingest.reference import load_deduction_codes
from tests.conftest import FIXTURES


@pytest.fixture
def client(db_url, conn, monkeypatch):
    monkeypatch.setenv("CPGOS_DATABASE_URL", db_url)
    return TestClient(app)


def test_health_lists_migrations(client):
    r = client.get("/api/health")
    assert r.status_code == 200
    assert r.json()["migrations_applied"][0] == "0001_provenance.sql"


def test_overview_on_empty_db_is_zero_not_fake(client):
    body = client.get("/api/overview").json()
    assert body["exposure"]["open_deductions"] == 0
    assert body["exposure"]["open_deduction_amount"] == "0"
    assert body["coverage"]["sales_observations"] == 0
    assert body["recent_runs"] == []


def test_overview_reflects_loaded_rows(client, conn):
    load_m5(conn, FIXTURES / "m5", origin="test_fixture", license_="fixture", pg_granularity="day", parquet_root=None)
    load_deduction_codes(conn)
    partner = conn.execute("SELECT partner_id FROM trading_partner WHERE name='KeHE'").fetchone()[0]
    conn.execute(
        """INSERT INTO deduction (claim_number, partner_id, amount, deduction_date, dispute_deadline, deduction_code_id)
           SELECT 'R-4471', %s, 514.80, current_date - 10, current_date + 5, deduction_code_id
           FROM deduction_code WHERE code='WP'""",
        (partner,),
    )
    body = client.get("/api/overview").json()
    assert body["exposure"]["open_deductions"] == 1
    assert body["exposure"]["open_deduction_amount"] == "514.80"  # exact string, not a float
    assert body["exposure"]["deductions_due_soon"] == 1 and body["exposure"]["due_soon_days"] == 21
    assert body["coverage"]["sales_observations"] == 13
    assert body["coverage"]["real_dataset_versions"] == 1  # only the KeHE table is real here
    assert body["recent_runs"][0]["data_origin"] == "test_fixture"
    assert body["recent_runs"][0]["scope"] == {"partial": False, "pg_granularity": "day"}

    ded = client.get("/api/deductions").json()[0]
    assert ded["code"] == "WP" and ded["code_family"] == "promotion" and ded["days_to_deadline"] == 5


def test_sales_series_and_404(client, conn):
    load_m5(conn, FIXTURES / "m5", origin="test_fixture", license_="fixture", pg_granularity="day", parquet_root=None)
    keys = client.get("/api/sales/series-keys").json()
    assert {k["sku_code"] for k in keys} == {"HOBBIES_1_001", "FOODS_3_090"}
    series = client.get("/api/sales/series", params={"sku_code": "FOODS_3_090", "store": "CA_1"}).json()
    assert len(series["points"]) == 3 and series["data_origin"] == "test_fixture"
    assert client.get("/api/sales/series", params={"sku_code": "NOPE_1_001", "store": "CA_1"}).status_code == 404


def test_datasets_report_license_and_presence(client):
    rows = {d["key"]: d for d in client.get("/api/datasets").json()}
    assert rows["kehe_deduction_codes"]["files_present"] is True
    assert rows["docile"]["method"] == "manual"


def test_api_connection_is_read_only(db_url, monkeypatch):
    monkeypatch.setenv("CPGOS_DATABASE_URL", db_url)
    gen = get_conn()
    conn = next(gen)
    with pytest.raises(psycopg.errors.ReadOnlySqlTransaction):
        conn.execute("INSERT INTO brand (name) VALUES ('should fail')")
    gen.close()


def test_bad_query_params_rejected(client):
    assert client.get("/api/deductions", params={"status": "open; DROP TABLE x"}).status_code == 422


def test_fixture_loads_never_count_as_real_versions(client, conn):
    load_m5(conn, FIXTURES / "m5", origin="test_fixture", license_="fixture", pg_granularity="day", parquet_root=None)
    rows = {d["key"]: d for d in client.get("/api/datasets").json()}
    assert rows["m5"]["versions_loaded"] == 0


def test_daily_and_weekly_rows_are_never_mixed(client, conn):
    load_m5(conn, FIXTURES / "m5", origin="test_fixture", license_="fixture", pg_granularity="day", parquet_root=None)
    load_m5(conn, FIXTURES / "m5", origin="test_fixture", license_="fixture", pg_granularity="week", parquet_root=None)
    day = {k["sku_code"]: k["total_units"] for k in client.get("/api/sales/series-keys").json()}
    week = {k["sku_code"]: k["total_units"] for k in client.get("/api/sales/series-keys", params={"granularity": "week"}).json()}
    assert day == week == {"FOODS_3_090": "15.000", "HOBBIES_1_001": "7.000"}  # not doubled
    s = client.get("/api/sales/series", params={"sku_code": "HOBBIES_1_001", "store": "CA_1", "granularity": "week"}).json()
    assert s["granularity"] == "week" and len(s["points"]) == 2


def test_empty_sales_returns_no_keys(client):
    assert client.get("/api/sales/series-keys").json() == []


def test_series_summary_matches_live_totals(client, conn):
    # The summary must always equal recomputing from the raw rows.
    load_m5(conn, FIXTURES / "m5", origin="test_fixture", license_="fixture", pg_granularity="day", parquet_root=None)
    load_m5(conn, FIXTURES / "m5", origin="test_fixture", license_="fixture", pg_granularity="week", parquet_root=None)
    live = conn.execute(
        """SELECT sku_id, store_id, granularity, count(*), sum(units), min(obs_date), max(obs_date)
           FROM sales_observation GROUP BY 1, 2, 3 ORDER BY 1, 2, 3""").fetchall()
    summary = conn.execute(
        """SELECT sku_id, store_id, granularity, observations, total_units, first_date, last_date
           FROM sales_series_stats ORDER BY 1, 2, 3""").fetchall()
    assert summary == live and len(live) == 4
    assert client.get("/api/overview").json()["coverage"]["sales_observations"] == 13 + 3


def test_finance_endpoints_on_a_reconciled_world(client, conn):
    from decimal import Decimal

    from cpgos.db import code_version
    from cpgos.finance import cashapp, deductions
    from cpgos.finance.evaluate import phase2a_report, save_report
    from cpgos.finance.world import build_world
    from tests.test_finance_world import cfg, sales_fixture

    load_deduction_codes(conn)
    rep = build_world(conn, sales_fixture(), cfg(p_promo_unsupported=1.0, p_false_late_fee=0.3))
    cashapp.apply(conn, cashapp.match_all(conn, "full"))
    deductions.save(conn, deductions.assess_all(conn))

    # Deadlines count from the world's clock, not today's date.
    assert client.get("/api/overview").json()["exposure"]["as_of"] == str(rep.as_of)

    queue = client.get("/api/deductions", params={"limit": 1000}).json()
    assert len(queue) == rep.deductions
    assert [q["priority_rank"] for q in queue] == list(range(1, len(queue) + 1))
    top = queue[0]
    assert Decimal(top["recoverable_amount"]) > deductions.DISPUTE_HANDLING_COST and top["days_to_deadline"] >= 0
    assert all(q["days_to_deadline"] == (date.fromisoformat(q["dispute_deadline"]) - rep.as_of).days for q in queue)

    detail = client.get(f"/api/deductions/{top['deduction_id']}").json()
    assert detail["evidence"] and detail["calculation_id"] and detail["engine_version"] == deductions.ENGINE_VERSION
    assert client.get("/api/deductions/999999").status_code == 404

    cash = client.get("/api/finance/cash-application").json()
    assert cash["cash_lines"] == cash["auto_applied"] + cash["in_review"] + cash["unmatched"] > 0
    assert all(item["suggested_invoice"] and item["explanation"] for item in cash["review_queue"])

    assert client.get("/api/evaluation/latest").json() is None
    save_report(conn, phase2a_report(conn), code_version())
    body = client.get("/api/evaluation/latest").json()["body"]
    assert body["cash_application"]["full"]["false_match_rate"]["k"] == 0
    assert body["deductions"]["false_approval"]["k"] == 0
    # The deduction section has a declared shape the web page relies on (the page crashed on a renamed key).
    assert set(body["deductions"]["report_region"]) >= {"regions", "false_dispute", "needs_evidence",
                                                         "recoverable_exact_to_the_cent_when_decided"}
    old = {**body, "deductions": {"deductions": 1, "recoverable_exact_to_the_cent": {"k": 1, "n": 1}}}
    conn.execute("INSERT INTO eval.report (kind, code_version, body) VALUES ('phase2a', 'old', %s)", (Jsonb(old),))
    r = client.get("/api/evaluation/latest")
    assert r.status_code == 409 and "make eval-recon" in r.json()["detail"]



def test_dataset_files_found_in_subfolders(client, tmp_path, monkeypatch):
    # CORD keeps its files in cord/data/ and cord/images/: the top-level-only check reported it missing.
    from cpgos.datasets import registry
    specs = registry.load_registry()
    spec = specs["cord"]
    nested = tmp_path / "cord"
    (nested / "data").mkdir(parents=True)
    (nested / "data" / "x.parquet").write_bytes(b"x")
    monkeypatch.setattr(type(spec), "raw_dir", property(lambda self: nested if self.key == "cord" else tmp_path / "none"))
    rows = {d["key"]: d for d in client.get("/api/datasets").json()}
    assert rows["cord"]["files_present"] is True


def test_a_stopped_database_says_so_instead_of_a_bare_500(monkeypatch):
    # 2026-11-04: Docker had stopped; every page showed "API returned 500: Internal Server Error".
    from cpgos.api import app as api
    monkeypatch.setenv("CPGOS_DATABASE_URL", "postgresql://nobody@127.0.0.1:1/none?connect_timeout=1")
    c = TestClient(api.app, raise_server_exceptions=False)
    for path in ("/api/datasets", "/api/overview", "/api/documents/queue"):
        r = c.get(path)
        assert r.status_code == 503 and "make db" in r.json()["detail"], path


def test_routing_history_skips_incomplete_runs_and_keeps_one_per_rule(client, conn):
    def report(policy, k, n, complete=True):
        w = {"accepted_correct": {"k": k, "n": n, "rate": k / n}, "straight_through": {"k": 1, "n": 2, "rate": 0.5}}
        body = {"policy": policy, "invoices": 2, "with_third_reader": w if complete else {"incomplete": "3 calls failed"}}
        conn.execute("INSERT INTO eval.report (kind, code_version, body) VALUES ('routing_holdout', 't', %s)", (Jsonb(body),))
    report("two-readers-1.1.0", 98, 100)
    report("two-readers-1.2.0", 1, 2, complete=False)
    report("two-readers-1.2.0", 99, 100)
    h = client.get("/api/evaluation/routing-history").json()
    assert [(x["policy"], x["wrong"]) for x in h] == [("two-readers-1.1.0", 2), ("two-readers-1.2.0", 1)]


def test_every_page_uses_the_same_urgency_window():
    """Issue #50: Today counted disputes due in 14 days while the deadline board said "21 days: act now"."""
    import re
    from pathlib import Path
    from cpgos.api import app as api_mod
    root = Path(__file__).resolve().parents[1] / "web"
    web = (root / "lib" / "deadlines.ts").read_text()
    assert int(re.search(r"DUE_SOON_DAYS = (\d+)", web).group(1)) == api_mod.DUE_SOON_DAYS
    for page in ("app/finance/DeadlineBoard.tsx", "app/page.tsx"):
        text = (root / page).read_text()
        assert not re.search(r"\b(14|21) days", text) and "x(21)" not in text, page
