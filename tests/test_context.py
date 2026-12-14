"""The context layer (docs/decisions.md 142): nothing dated after the as-of time, nothing known left out.

Example: a claim that arrived on 2016-03-02, asked about "as of 2016-01-15", must not see a POS week that
closed in February or a claim that arrived in February; asked "as of 2016-03-02" it must see every POS week
whose feed had arrived and every claim that arrived before that day.
"""

from __future__ import annotations

import random
from datetime import timedelta

from cpgos import context
from cpgos.agent import investigate as inv
from cpgos.context_audit import completeness, leaks
from tests.test_agent_investigate import _world

PAIRS = 1000


def _cases(conn):
    _world(conn, damage={"p_claim_store_missing": 0.3, "p_pos_week_missing": 0.2}, p_promo_overclaim=0.5)
    inv.save(conn, inv.investigate(conn))
    return conn.execute("""SELECT c.case_id, d.deduction_date, coalesce(d.period_start, d.deduction_date)
                           FROM investigation_case c JOIN deduction d USING (deduction_id) ORDER BY 1""").fetchall()


def test_a_thousand_random_cases_and_times_see_nothing_from_the_future_and_miss_nothing(conn):
    cases = _cases(conn)
    assert len(cases) >= 20
    rng = random.Random(142)
    seen = {"rows": 0, "pos": 0, "earlier": 0, "before_arrival": 0}
    for _ in range(PAIRS):
        cid, arrived, p0 = rng.choice(cases)
        lo, hi = p0 - timedelta(days=60), arrived + timedelta(days=90)
        as_of = lo + timedelta(days=rng.randint(0, (hi - lo).days))
        ctx = context.assemble(conn, cid, as_of)
        assert leaks(conn, ctx) == [], (cid, as_of)
        assert completeness(conn, ctx) == [], (cid, as_of)
        src = {s["key"]: s for s in ctx["sources"]}
        seen["rows"] += sum(s["count"] for s in ctx["sources"])
        seen["pos"] += src["pos"]["count"]
        seen["earlier"] += src["earlier_claims"]["count"]
        seen["before_arrival"] += not ctx["claim_received"]
    # The check is only worth something if the answers were not empty: POS weeks and earlier claims were seen.
    assert seen["pos"] > 0 and seen["earlier"] > 0 and seen["before_arrival"] > 0


def test_the_default_time_is_when_the_claim_arrived_and_freshness_is_measured_from_it(conn):
    cid, arrived, _ = _cases(conn)[0]
    ctx = context.assemble(conn, cid)
    assert ctx["as_of"] == ctx["claim_arrived"] == arrived.isoformat() and ctx["claim_received"]
    for s in ctx["sources"]:
        if s["newest"] is not None:
            assert s["freshness_days"] == (arrived - __import__("datetime").date.fromisoformat(s["newest"])).days >= 0
    assert {s["key"] for s in ctx["sources"]} == set(context.LABELS)


def test_a_pos_week_is_unknown_until_its_feed_arrives(conn):
    """Regression guard for the rule itself: a week starting on day 0 is known on day 9, not before."""
    cases = _cases(conn)
    row = conn.execute("""SELECT c.case_id, w.week_start FROM investigation_case c
                          JOIN observed.deduction d USING (deduction_id)
                          JOIN observed.retailer_pos_week w ON w.store_id = d.store_id AND w.sku_id = d.sku_id
                          WHERE w.week_start >= d.period_start ORDER BY 1, 2 LIMIT 1""").fetchone()
    assert row is not None and cases
    cid, week = row

    def has(as_of):
        ctx = context.assemble(conn, cid, as_of)
        return week.isoformat() in [r["week"] for r in ctx["sources"][0]["rows"]]
    assert not has(week + timedelta(days=context.POS_KNOWN - 1))
    assert has(week + timedelta(days=context.POS_KNOWN))


def test_the_audit_catches_a_leak(conn):
    """The checker is not a rubber stamp: a context answer carrying a week from after the as-of day fails."""
    cid, arrived, _ = _cases(conn)[0]
    ctx = context.assemble(conn, cid)
    ctx["sources"][0]["rows"].append({"week": (arrived + timedelta(days=7)).isoformat(), "units": 1.0})
    assert leaks(conn, ctx)


def test_works_on_the_api_connection_and_gives_the_role_back(conn):
    """Regression: the API's connection returns dict rows, and `count, newest = fetchone()` then unpacked the
    dict's keys (the strings 'count' and 'max'), a 500 on every case with a claim. And inside an open
    transaction the agent role leaked to the caller's next query."""
    from psycopg.rows import dict_row
    cid, _, _ = _cases(conn)[0]
    conn.row_factory = dict_row
    with conn.transaction():                                     # an open transaction, as in the API
        ctx = context.assemble(conn, cid)
        assert conn.execute("SELECT current_user = session_user AS same").fetchone()["same"]
    assert isinstance(ctx["sources"][5]["count"], int)
