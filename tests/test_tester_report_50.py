"""Numbers the first tester found disagreeing across pages (issue #50): each now agrees, or says which population
it counts. Each test would have caught the original mismatch."""

from __future__ import annotations

from decimal import Decimal

from fastapi.testclient import TestClient
from psycopg.types.json import Jsonb

from cpgos.api import app as api
from tests.test_agent_investigate import _world


def test_unposted_cash_is_explained_by_its_two_parts(conn, db_url, monkeypatch):
    """Today showed $197,329 waiting; Cash & deductions showed $159,238.20 unposted. Both were right: the second is
    the first less what retailers deducted ($38,091.40). The page now shows that sum, and it must always add up."""
    _world(conn)
    monkeypatch.setenv("CPGOS_DATABASE_URL", db_url)
    c = TestClient(api.app).get("/api/finance/cash-application?limit=5").json()
    assert Decimal(c["deducted_on_remittances"]) > 0
    assert Decimal(c["not_posted_amount"]) - Decimal(c["deducted_on_remittances"]) == Decimal(c["unapplied_cash"])


def test_the_headline_agent_result_is_on_the_proof_page_without_its_claim_list(conn, db_url, monkeypatch):
    """The 1-against-24 headline came from the 8-ledger report, which the Proof page never showed."""
    side = {"false_disputes": {"k": 1, "n": 807, "rate": 0.0012, "ci95": [0.0002, 0.007]},
            "false_approvals": {"k": 1, "n": 1890, "rate": 0.0005, "ci95": None}, "undecided_or_requests": 249}
    body = {"agent": "agent-1.4.0", "worlds": 8, "claims": [{"claim": f"R-{i}"} for i in range(3000)],
            "all_regions": {"claims": 2946, "agent": side, "engine": side,
                            "paired": {"false_disputes": {"p_value": 2e-06}}}}
    conn.execute("INSERT INTO eval.report (kind, code_version, body) VALUES ('agent_seeds', 'x', %s)", (Jsonb(body),))
    monkeypatch.setenv("CPGOS_DATABASE_URL", db_url)
    r = TestClient(api.app).get("/api/evaluation/agent-seeds").json()
    assert r["worlds"] == 8 and r["all_regions"]["agent"]["false_disputes"]["k"] == 1 and "claims" not in r
