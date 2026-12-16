"""dbt over the existing database (docs/decisions.md 134): every model and dbt test passes on a freshly
built ledger, the marts agree with the app's own review queue, dbt's role cannot read verified labels or
change a ledger row, and the committed lineage graph matches the models.

dbt runs from its own environment (.venv-dbt; make dbt-setup). Without it these tests skip locally; CI sets
CPGOS_REQUIRE_DBT=1, so there a missing dbt is a failure, never a silent skip.
"""

from __future__ import annotations

import json
import os

import psycopg
import pytest

from cpgos import analytics
from cpgos.agent import cases
from cpgos.agent import investigate as inv
from tests.test_agent_investigate import _world


def _need_dbt():
    if not analytics.dbt_bin().exists():
        if os.environ.get("CPGOS_REQUIRE_DBT") == "1":
            pytest.fail(f"CPGOS_REQUIRE_DBT=1 but dbt is not at {analytics.dbt_bin()}")
        pytest.skip("dbt not installed; run make dbt-setup")


@pytest.fixture
def built(conn, db_url, tmp_path):
    _need_dbt()
    _world(conn, damage={"p_promo_missing": 0.5, "p_receipt_missing": 0.3}, p_promo_overclaim=0.5)
    inv.save(conn, inv.investigate(conn))
    r = analytics.run(["build"], db_url, target=tmp_path / "target", capture=True)
    assert r.returncode == 0, r.stdout[-4000:]
    assert "ERROR=0" in r.stdout and "PASS=" in r.stdout
    return conn


def test_every_model_and_dbt_test_passes_and_marts_are_filled(built):
    n = built.execute("SELECT count(*) FROM analytics_marts.fct_deductions").fetchone()[0]
    assert n == built.execute("SELECT count(*) FROM deduction").fetchone()[0] > 0
    states = dict(built.execute("SELECT application_state, count(*) FROM analytics_marts.fct_remittance_lines GROUP BY 1").fetchall())
    assert states.get("deduction") == built.execute("SELECT count(DISTINCT remittance_line_id) FROM deduction").fetchone()[0]


def test_the_deduction_mart_agrees_with_the_review_queue(built):
    """Same 'latest' rule as cpgos/agent/cases.py, so analytics and the app cannot disagree about a claim."""
    app = {r["case_id"]: (r["agent_action"], r["engine_verdict"]) for r in cases.queue(built, limit=100000)}
    mart = {r[0]: (r[1], r[2]) for r in built.execute(
        "SELECT case_id, agent_action, engine_verdict FROM analytics_marts.fct_deductions WHERE case_id IS NOT NULL")}
    assert app and mart == app


@pytest.mark.parametrize("sql", [
    "SELECT count(*) FROM eval.gt_deduction",             # verified labels
    "SELECT count(*) FROM evidence.claim_ref_damage",     # the hidden damage overlay
    "SELECT store_id FROM deduction LIMIT 1",             # the true store
    "UPDATE deduction SET status = 'disputed'",           # any ledger write
    "UPDATE cash_application SET status = 'approved'",
])
def test_dbt_role_cannot_read_labels_or_write_the_ledger(conn, sql):
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        with conn.transaction():
            conn.execute("SET LOCAL ROLE cpgos_analytics")
            conn.execute(sql)


def test_dbt_role_reads_real_sales_but_still_not_the_claim_store(conn):
    """The analyst models read the real weekly sales (migration 0028); the claim's true store stays hidden (0025)."""
    with conn.transaction():
        conn.execute("SET LOCAL ROLE cpgos_analytics")
        for t in ("sales_observation", "product", "store"):
            conn.execute(f"SELECT count(*) FROM {t}")
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        with conn.transaction():
            conn.execute("SET LOCAL ROLE cpgos_analytics")
            conn.execute("SELECT store_id FROM deduction LIMIT 1")


def test_analyst_marts_cover_every_claim_invoice_and_store(built):
    q = lambda sql: built.execute(sql).fetchone()[0]
    assert q("SELECT count(*) FROM analytics_marts.mart_deduction_aging") == q("SELECT count(*) FROM deduction") > 0
    assert q("SELECT count(*) FROM analytics_marts.mart_repeat_claims") == q("SELECT count(*) FROM deduction")
    assert q("SELECT count(*) FROM analytics_marts.fct_invoice_payments") == q("SELECT count(*) FROM invoice") > 0
    # Collected means approved: no invoice is ever shown as paid past its total.
    assert q("SELECT count(*) FROM analytics_marts.fct_invoice_payments WHERE matched_cash > total_amount") == 0
    queue = [r[0] for r in built.execute(
        "SELECT queue_position FROM analytics_marts.mart_deduction_aging WHERE disputable_now ORDER BY 1")]
    assert queue == list(range(1, len(queue) + 1))


def test_committed_lineage_graph_matches_the_models(db_url, tmp_path):
    _need_dbt()
    r = analytics.run(["parse"], db_url, target=tmp_path / "target", capture=True)
    assert r.returncode == 0, r.stdout[-2000:]
    manifest = json.loads((tmp_path / "target" / "manifest.json").read_text())
    assert analytics.LINEAGE_DOC.read_text() == analytics.lineage_doc(manifest), "docs/dbt.md is stale: run make dbt-docs"


def test_connection_details_reach_dbt_only_as_variables_and_telemetry_is_off():
    env = analytics.dbt_env("postgresql://u:secret@db.example:6543/ledger")
    assert (env["CPGOS_DBT_HOST"], env["CPGOS_DBT_PORT"], env["CPGOS_DBT_USER"], env["CPGOS_DBT_DBNAME"]) == \
        ("db.example", "6543", "u", "ledger")
    assert env["DO_NOT_TRACK"] == "1" and env["DBT_SEND_ANONYMOUS_USAGE_STATS"] == "false"


def test_the_releases_page_numbers_releases_as_the_dbt_mart_does(conn, db_url, tmp_path, monkeypatch):
    """One rule for "release N of a kind", in two places: the API (for the page) and dbt's mart."""
    _need_dbt()
    from fastapi.testclient import TestClient
    from psycopg.types.json import Jsonb
    from cpgos.api import app as api
    for code, day, rate in (("b", "2026-10-31", 0.99), ("a", "2026-10-30", 0.98), ("c", "2026-10-31", 0.97)):
        conn.execute("INSERT INTO eval.report (kind, code_version, body, created_at) VALUES ('routing_holdout', %s, %s, %s)",
                     (code, Jsonb({"policy": code, "two_readers_only": {"accepted_correct": {"rate": rate, "k": 1, "n": 1}}}), day))
    r = analytics.run(["build", "--select", "+mart_eval_releases"], db_url, target=tmp_path / "target", capture=True)
    assert r.returncode == 0, r.stdout[-3000:]
    mart = dict(conn.execute("SELECT report_id, release_number FROM analytics_marts.mart_eval_releases "
                             "WHERE kind = 'routing_holdout'").fetchall())
    monkeypatch.setenv("CPGOS_DATABASE_URL", db_url)
    page = TestClient(api.app).get("/api/releases").json()
    route = next(t for t in page["tracks"] if t["kind"] == "routing_holdout")["releases"]
    assert {x["report_id"]: x["release"] for x in route} == mart and len(mart) == 3
