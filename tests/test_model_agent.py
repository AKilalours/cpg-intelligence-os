"""The model-chosen tool loop (docs/decisions.md 127): the finalize guardrails (no test here calls a
model -- a scripted fake stands in, the same way tests/test_llm.py never calls a real provider), and
an end-to-end run against a small built world.
"""

from __future__ import annotations

import json
from decimal import Decimal

from cpgos.agent import investigate as inv
from cpgos.agent.model_agent import (MAX_STEPS, TOOL_NAMES, _finalize, _run_tool, investigate_with_model)
from cpgos.agent.retrieval import Retriever, build_corpus
from cpgos.agent.tools import Tools
from cpgos.finance import deductions, evidence
from cpgos.finance.world import build_world
from cpgos.ingest.reference import load_deduction_codes
from cpgos.llm.base import LLMError, LLMResponse
from tests.test_finance_world import cfg, sales_fixture


class ScriptedFake:
    """A provider that answers one scripted JSON response per call, in order."""
    name = "fake"

    def __init__(self, responses: list[dict]):
        self.model, self.responses, self.calls = "fake-1", list(responses), 0

    def model_digest(self):
        return "sha256:fake"

    def complete(self, req):
        if self.calls >= len(self.responses):
            raise LLMError("scripted fake ran out of responses")
        text = json.dumps(self.responses[self.calls])
        self.calls += 1
        return LLMResponse(text, json.loads(text), self.name, self.model, "sha256:fake", 10, 5, 0.01)


class AlwaysFails:
    name = "fake"
    model = "fake-1"

    def model_digest(self):
        return "sha256:fake"

    def complete(self, req):
        raise LLMError("the provider is unreachable")


def _world(conn, damage: dict | None = None, **kw):
    load_deduction_codes(conn)
    sales = sales_fixture(weeks=kw.get("weeks", 40))
    build_world(conn, sales, cfg(**kw))
    if damage is not None:
        evidence.degrade(conn, evidence.EvidenceConfig(**{k: 0.0 for k in evidence.EvidenceConfig.__dataclass_fields__
                                                          if k.startswith("p_")} | damage))
    deductions.save(conn, deductions.assess_all(conn))


def _retriever(conn) -> Retriever:
    partner = conn.execute("SELECT partner_id FROM trading_partner WHERE partner_type = 'distributor'").fetchone()[0]
    return Retriever(build_corpus(conn, partner), use_embeddings=False, fuzzy_ref=True, beta=0.5)


# ---------- _finalize: the guardrails that keep a model from inventing a number ----------

def _finding(verdict="partially_valid", recoverable="12.34"):
    return inv.Finding(1, "R-0000001", verdict, "some_rule", "accept", "", Decimal(recoverable))


def test_decide_accept_with_no_established_support():
    f = _finalize(_finding(), {"amount": "10.00"}, "accept", "looks fine", None, {})
    assert f.action == "accept" and f.recoverable == Decimal(0)


def test_decide_request_uses_the_named_document_or_a_default():
    f = _finalize(_finding(), {"amount": "10.00"}, "request", "need more", "proof of delivery", {})
    assert f.action == "request" and f.request == "proof of delivery" and f.reason == "need more"
    f2 = _finalize(_finding(), {"amount": "10.00"}, "request", "", None, {})
    assert f2.action == "request" and f2.request                                   # falls back, never empty


def test_a_malformed_action_is_treated_as_a_request():
    f = _finalize(_finding(), {"amount": "10.00"}, "maybe", "unsure", None, {})
    assert f.action == "request"


def test_disputing_a_needs_evidence_claim_with_no_support_is_refused():
    """The engine never computed a number for this claim, and the loop never established one either:
    disputing would invent a figure, so it is turned into a request instead (docs/decisions.md 127)."""
    f = _finalize(_finding(verdict="needs_evidence", recoverable="0"), {"amount": "50.00"}, "dispute",
                 "does not look right", None, {})
    assert f.action == "request"
    assert "inventing" in f.reason or "no support" in f.reason


def test_disputing_an_already_decided_claim_falls_back_to_the_engines_own_number():
    """The engine already computed a figure (partially_valid/invalid); without new evidence, the loop
    trusts that number rather than guessing a different one."""
    f = _finalize(_finding(verdict="partially_valid", recoverable="12.34"), {"amount": "50.00"}, "dispute",
                 "not supported", None, {})
    assert f.action == "dispute" and f.recoverable == Decimal("12.34")


def test_established_support_overrides_the_models_stated_action():
    """A tool found real support that covers the claim in full: the computed verdict wins over whatever
    the model said, exactly like today's _infer_store and _resolve_invoice (docs/decisions.md 127)."""
    f = _finalize(_finding(verdict="needs_evidence", recoverable="0"), {"amount": "50.00"}, "dispute",
                 "thought it was unsupported", None, {"computed_support": Decimal("50.00")})
    assert f.action == "accept" and f.recoverable == Decimal(0)


def test_established_support_that_only_partly_covers_the_claim_is_a_dispute():
    f = _finalize(_finding(verdict="needs_evidence", recoverable="0"), {"amount": "50.00"}, "accept",
                 "", None, {"computed_support": Decimal("20.00")})
    assert f.action == "dispute" and f.recoverable == Decimal("30.00")


def test_calculation_ids_from_tools_are_carried_onto_the_finding():
    f = _finalize(_finding(), {"amount": "50.00"}, "accept", "", None, {"calculation_ids": [7, 8]})
    assert f.calculation_ids == [7, 8]


# ---------- the loop itself, with a scripted provider (no model call) ----------

def test_a_valid_claim_never_calls_the_provider(conn):
    _world(conn, damage={})
    partner = conn.execute("SELECT partner_id FROM trading_partner WHERE partner_type = 'distributor'").fetchone()[0]
    did = conn.execute("""SELECT d.deduction_id FROM deduction d JOIN deduction_assessment a USING (deduction_id)
                         WHERE a.verdict = 'valid' LIMIT 1""").fetchone()[0]
    fake = ScriptedFake([])   # would raise if called at all
    out = investigate_with_model(conn, fake, _retriever(conn), [did])
    assert out[0].action == "accept" and out[0].tool_calls == [] and fake.calls == 0


def test_an_unreachable_provider_falls_back_to_a_request(conn):
    _world(conn, damage={"p_claim_store_missing": 1.0}, p_promo_overclaim=0.5)
    did = conn.execute("""SELECT d.deduction_id FROM deduction d JOIN deduction_assessment a USING (deduction_id)
                         WHERE a.verdict != 'valid' LIMIT 1""").fetchone()[0]
    out = investigate_with_model(conn, AlwaysFails(), _retriever(conn), [did])
    assert out[0].action == "request"


def test_the_loop_resolves_a_missing_store_the_same_way_as_infer_store(conn):
    """Mirrors tests/test_retrieval.py's exact-join equivalent: a scan-back with no store, resolved via
    promotions then pos, reaching the same accept/dispute today's _infer_store would (docs/decisions.md 127)."""
    _world(conn, damage={"p_claim_store_missing": 1.0}, p_promo_overclaim=0.5)
    r = _retriever(conn)
    today = {f.deduction_id: f for f in inv.investigate(conn)}
    missing = [f for f in today.values() if f.engine_rule == "scan_back_missing_fields"]
    assert missing, "scenario did not occur"
    script = [{"next": "promotions", "why": "find the store"}, {"next": "pos", "why": "match claimed units"},
              {"next": "decide", "why": "resolved", "action": "dispute"}]   # "dispute" on purpose: support must override it
    for f0 in missing:
        fake = ScriptedFake(script)
        out = investigate_with_model(conn, fake, r, [f0.deduction_id])[0]
        assert out.action == f0.action and out.recoverable == f0.recoverable, (f0.deduction_id, out.action, f0.action)
        assert [t["tool"] for t in out.tool_calls] == ["promotions", "pos"]


def test_running_out_of_steps_keeps_support_already_established(conn):
    """Regression (docs/decisions.md 127): discarding ctx on timeout flipped a correct accept into an
    unnecessary request the first time this was tried against a real model."""
    _world(conn, damage={"p_claim_store_missing": 1.0}, p_promo_overclaim=0.5)
    r = _retriever(conn)
    today = {f.deduction_id: f for f in inv.investigate(conn)}
    missing = [f for f in today.values() if f.engine_rule == "scan_back_missing_fields"]
    assert missing, "scenario did not occur"
    f0 = missing[0]
    # Every step calls "promotions" then "pos" repeatedly (never "decide"); pos still computes support
    # once it is called with a known store, so the fallback must use it rather than discard it.
    script = [{"next": "promotions", "why": "x"}] + [{"next": "pos", "why": "x"}] * (MAX_STEPS - 1)
    out = investigate_with_model(conn, ScriptedFake(script), r, [f0.deduction_id])[0]
    assert len(out.tool_calls) == MAX_STEPS
    assert out.action == f0.action and out.recoverable == f0.recoverable


def test_an_unknown_next_value_with_no_action_is_treated_as_a_request(conn):
    _world(conn, damage={})
    did = conn.execute("""SELECT d.deduction_id FROM deduction d JOIN deduction_assessment a USING (deduction_id)
                         WHERE a.verdict != 'valid' LIMIT 1""").fetchone()[0]
    fake = ScriptedFake([{"next": "fly_to_the_moon", "why": "not a real tool"}])
    out = investigate_with_model(conn, fake, _retriever(conn), [did])[0]
    assert out.action == "request"


# ---------- tool dispatch: a shortage/late-fee claim has no item/period for promotions or pos ----------

def test_promotions_and_pos_guard_a_claim_with_no_period(conn):
    _world(conn, damage={})
    partner = conn.execute("SELECT partner_id FROM trading_partner WHERE partner_type = 'distributor'").fetchone()[0]
    with conn.transaction():
        conn.execute("SET LOCAL ROLE cpgos_agent")
        did = conn.execute("""SELECT d.deduction_id FROM deduction d JOIN deduction_code c USING (deduction_code_id)
                              WHERE c.code = 'IA' LIMIT 1""").fetchone()[0]
        t = Tools(conn)
        c = t.claim(did)
        ctx = {}
        assert "no item and period" in _run_tool("promotions", t, c, None, ctx)
        assert "no item and period" in _run_tool("pos", t, c, None, ctx)
        assert ctx == {}


def test_tool_names_are_exactly_what_decisions_md_127_names():
    assert set(TOOL_NAMES) == {"promotions", "pos", "invoice", "earlier_claims", "retrieval"}
