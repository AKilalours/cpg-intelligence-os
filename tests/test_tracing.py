"""Tracing every model call (docs/decisions.md 135): spans are captured in memory here, never sent anywhere.

Each model call is one LLM span with provider, model, build, tokens, prompt, output and replayed; the
caller's parent span carries its prompt version and verification result. With tracing off (the default)
nothing is recorded at all.
"""

from __future__ import annotations

import pytest
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

from cpgos import tracing
from cpgos.agent import letter as L
from cpgos.llm.base import LLMRequest, LLMResponse, Recorder
from tests.test_letter import CALCS, CLAIM, DISPUTE


class Fake:
    name, model = "fake", "fake-1"

    def __init__(self, text):
        self.text = text

    def model_digest(self):
        return "sha256:abc"

    def complete(self, req):
        return LLMResponse(self.text, None, "fake", self.model, "sha256:abc", 40, 12, 0.5)


@pytest.fixture
def spans():
    exporter = InMemorySpanExporter()
    p = TracerProvider()
    p.add_span_processor(SimpleSpanProcessor(exporter))
    tracing.set_provider(p)
    yield exporter
    tracing.set_provider(None)


def _by_name(exporter):
    return {s.name: s for s in exporter.get_finished_spans()}


def test_every_model_call_is_one_llm_span_with_model_tokens_and_replay(spans, tmp_path):
    rec = Recorder(Fake("hello"), "auto", tmp_path)
    rec.complete(LLMRequest(system="sys", prompt="say hello"))
    rec.complete(LLMRequest(system="sys", prompt="say hello"))          # second time: replayed
    first, second = [s for s in spans.get_finished_spans() if s.name == "llm.complete"]
    a = first.attributes
    assert a["openinference.span.kind"] == "LLM" and a["llm.provider"] == "fake" and a["llm.model_name"] == "fake-1"
    assert a["cpgos.model_digest"] == "sha256:abc" and a["llm.token_count.prompt"] == 40
    assert a["llm.token_count.completion"] == 12 and a["llm.token_count.total"] == 52
    assert a["input.value"].endswith("say hello") and a["output.value"] == "hello"
    assert a["cpgos.replayed"] is False and second.attributes["cpgos.replayed"] is True
    assert first.end_time > first.start_time                              # latency is the span's own duration


def test_a_letter_span_carries_the_verification_result_above_its_model_call(spans, tmp_path):
    rec = Recorder(Fake("We dispute claim R-0000268. You owe us $512.50."), "auto", tmp_path)
    out = L.draft(CLAIM, DISPUTE, CALCS, "Northfield Pantry Co.", "KeHE", model=L.model_writer(rec))
    assert out["source"] == "template"                                    # the invented $512.50 was refused
    s = _by_name(spans)
    d, llm = s["letter.draft"], s["llm.complete"]
    assert llm.parent.span_id == d.context.span_id                        # the model call sits under the letter
    assert d.attributes["cpgos.prompt_version"] == L.PROMPT_VERSION
    assert d.attributes["cpgos.verification.passed"] is False
    assert d.attributes["cpgos.verification.unsupported_numbers"] == '["512.50"]'
    assert d.attributes["cpgos.verification.used"] == "template"


def test_tracing_off_by_default_records_nothing(tmp_path, monkeypatch):
    monkeypatch.delenv("CPGOS_TRACING", raising=False)
    monkeypatch.setattr(tracing.config, "get", lambda k, d=None: None)
    tracing.set_provider(None)
    tracing._configured = False
    with tracing.span("x") as s:
        assert not s.is_recording()
    Recorder(Fake("hi"), "auto", tmp_path).complete(LLMRequest(system="s", prompt="p"))   # still works untraced


def test_an_agent_claim_span_records_what_the_agent_decided(spans, conn):
    """Regression: the agent span read a field Finding does not have (f.verdict) and broke every model-agent
    run once tracing code was added; only unrelated tests noticed. This checks the span itself."""
    from cpgos.agent.model_agent import MODEL_AGENT_VERSION, investigate_with_model
    from tests.test_model_agent import AlwaysFails, _retriever, _world
    _world(conn, damage={"p_claim_store_missing": 1.0}, p_promo_overclaim=0.5)
    did = conn.execute("""SELECT d.deduction_id FROM deduction d JOIN deduction_assessment a USING (deduction_id)
                         WHERE a.verdict != 'valid' LIMIT 1""").fetchone()[0]
    out = investigate_with_model(conn, AlwaysFails(), _retriever(conn), [did])
    a = _by_name(spans)["agent.claim"].attributes
    assert a["cpgos.agent_version"] == MODEL_AGENT_VERSION and a["cpgos.action"] == out[0].action == "request"
    assert a["cpgos.engine_verdict"] == out[0].engine_verdict and a["cpgos.deduction_id"] == did


FAKE_KEY = "lsv2-test-NOT-A-REAL-KEY"


@pytest.fixture
def exporters(monkeypatch):
    """Record what our code asks the OTLP exporter for, without relying on the exporter's private fields."""
    import opentelemetry.exporter.otlp.proto.http.trace_exporter as otlp
    from opentelemetry.sdk.trace.export import SpanExporter, SpanExportResult
    made = []

    class Recording(SpanExporter):
        def __init__(self, endpoint=None, headers=None, **kw):
            made.append({"endpoint": endpoint, "headers": headers or {}})

        def export(self, spans):
            return SpanExportResult.SUCCESS
    monkeypatch.setattr(otlp, "OTLPSpanExporter", Recording)
    return made


def test_without_a_key_nothing_is_sent_to_langsmith(exporters):
    """Decision 141: no key, no LangSmith. Neither destination on: no provider at all (nothing is sent)."""
    assert tracing.build_provider(phoenix=False, langsmith_key=None) is None and exporters == []
    tracing.build_provider(phoenix=True, langsmith_key=None).shutdown()
    assert [e["endpoint"] for e in exporters] == [tracing.DEFAULT_ENDPOINT]


def test_with_a_key_the_same_spans_also_go_to_langsmith(exporters):
    tracing.build_provider(phoenix=True, langsmith_key=FAKE_KEY).shutdown()
    by = {e["endpoint"]: e for e in exporters}
    assert set(by) == {tracing.DEFAULT_ENDPOINT, tracing.LANGSMITH_ENDPOINT}
    assert by[tracing.LANGSMITH_ENDPOINT]["headers"] == {"x-api-key": FAKE_KEY, "Langsmith-Project": "cpgos"}
    assert by[tracing.DEFAULT_ENDPOINT]["headers"] == {}               # the key never goes to Phoenix


def test_the_key_never_lands_in_a_span(spans, tmp_path, monkeypatch):
    monkeypatch.setenv("LANGSMITH_API_KEY", FAKE_KEY)
    rec = Recorder(Fake("hello"), "auto", tmp_path)
    rec.complete(LLMRequest(system="sys", prompt="say hello"))
    for s in spans.get_finished_spans():
        assert FAKE_KEY not in str(dict(s.attributes))
