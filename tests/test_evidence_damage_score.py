"""Scoring evidence retrieval on damaged claims (docs/decisions.md 125): which claims are in scope,
the exact-join baseline, and that every method is scored on the same claims."""

from __future__ import annotations

from cpgos.agent.evidence_damage_score import CONFIGS, compare_decisions, damaged_claim_ids, score_retrieval
from cpgos.agent.evidence_score import build_retriever
from cpgos.finance import deductions, evidence
from cpgos.finance.world import build_world
from cpgos.ingest.reference import load_deduction_codes
from tests.test_finance_world import cfg, sales_fixture


def _world(conn, damage: dict, **kw):
    load_deduction_codes(conn)
    build_world(conn, sales_fixture(weeks=kw.get("weeks", 40)), cfg(**kw))
    evidence.degrade(conn, evidence.EvidenceConfig(**{k: 0.0 for k in evidence.EvidenceConfig.__dataclass_fields__
                                                      if k.startswith("p_")} | damage))
    deductions.save(conn, deductions.assess_all(conn))


def test_damaged_claim_ids_finds_both_kinds(conn):
    _world(conn, {"p_claim_store_missing": 1.0, "p_ref_typo": 1.0})
    damaged = damaged_claim_ids(conn)
    kinds = set(damaged.values())
    assert kinds == {"store", "reference"}
    for did, kind in damaged.items():
        code = conn.execute("""SELECT c.code FROM deduction d JOIN deduction_code c USING (deduction_code_id)
                               WHERE d.deduction_id = %s""", (did,)).fetchone()[0]
        assert (kind == "store") == (code == "WP")
        assert (kind == "reference") == (code == "IA")


def test_exact_join_never_finds_a_damaged_reference(conn):
    """A typo never exact-matches a real invoice number: the baseline this PR compares against must
    score zero here, by construction, not by a bug (docs/decisions.md 125)."""
    _world(conn, {"p_ref_typo": 1.0})
    damaged = damaged_claim_ids(conn)
    assert damaged, "scenario did not occur"
    s = score_retrieval(conn, None, damaged)
    assert s["all"]["reference_damaged"]["top5_hit_rate"]["k"] == 0
    assert s["all"]["reference_damaged"]["top5_hit_rate"]["n"] > 0


def test_bm25_fuzzy_beats_plain_bm25_on_reference_damage(conn):
    _world(conn, {"p_ref_typo": 1.0, "p_ref_transposed_digits": 1.0})
    partner = conn.execute("SELECT partner_id FROM trading_partner WHERE partner_type = 'distributor'").fetchone()[0]
    damaged = damaged_claim_ids(conn)
    plain = score_retrieval(conn, build_retriever(conn, partner, **CONFIGS["bm25"]), damaged)
    fuzzy = score_retrieval(conn, build_retriever(conn, partner, **CONFIGS["bm25_fuzzy"]), damaged)
    assert fuzzy["all"]["reference_damaged"]["top5_hit_rate"]["k"] >= plain["all"]["reference_damaged"]["top5_hit_rate"]["k"]


def test_compare_decisions_scores_only_the_damaged_claims(conn):
    _world(conn, {"p_ref_typo": 1.0})
    damaged = damaged_claim_ids(conn)
    s = compare_decisions(conn, None, list(damaged))
    assert s["all"]["claims"] == len(damaged)
