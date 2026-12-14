"""OpenTelemetry tracing around every model call (docs/decisions.md 135).

Off unless enabled. CPGOS_TRACING=phoenix sends spans over OTLP/HTTP to a self-hosted Arize Phoenix
(`make phoenix`, http://127.0.0.1:6006). Only if LANGSMITH_API_KEY is set do the same spans also go to LangSmith
(decision 141); without it nothing leaves the machine. Attribute names follow OpenInference,
the convention Phoenix reads, so latency, tokens and model show up in its views; project-specific facts
(model build, replayed, verification) are under "cpgos.".

    with tracing.span("letter.draft", **{"cpgos.prompt_version": v}) as s:
        ...                                       # model calls inside become child spans
        tracing.annotate(s, **{"cpgos.verification.passed": True})
"""

from __future__ import annotations

import json
from contextlib import contextmanager

from opentelemetry import trace

from cpgos import config

PROJECT = "cpgos"
DEFAULT_ENDPOINT = "http://127.0.0.1:6006/v1/traces"
# Optional second destination (docs/decisions.md 141): only when LANGSMITH_API_KEY is set. The key is passed to
# the exporter's header and nowhere else: never logged, printed, stored in a span or written to disk.
LANGSMITH_ENDPOINT = "https://api.smith.langchain.com/otel/v1/traces"
MAX_TEXT = 20_000          # prompt and output are kept, but never unbounded

_provider: trace.TracerProvider | None = None
_configured = False


def set_provider(provider: trace.TracerProvider | None) -> None:
    """Use this provider (tests pass one with an in-memory exporter); None returns to the configured one."""
    global _provider, _configured
    _provider, _configured = provider, provider is not None


def _configure() -> None:
    global _provider, _configured
    if _configured:
        return
    _configured = True
    _provider = build_provider(phoenix=(config.get("CPGOS_TRACING") or "").lower() == "phoenix",
                               langsmith_key=config.get("LANGSMITH_API_KEY") or None)


def build_provider(phoenix: bool, langsmith_key: str | None):
    """A provider exporting to Phoenix (local), LangSmith (only with a key), both, or None when neither is on:
    then the API's own no-op tracer is used and nothing is sent anywhere."""
    if not phoenix and not langsmith_key:
        return None
    from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
    from opentelemetry.sdk.resources import Resource
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import BatchSpanProcessor
    p = TracerProvider(resource=Resource.create({"service.name": PROJECT, "openinference.project.name": PROJECT}))
    if phoenix:
        p.add_span_processor(BatchSpanProcessor(OTLPSpanExporter(endpoint=config.get("CPGOS_OTLP_ENDPOINT") or DEFAULT_ENDPOINT)))
    if langsmith_key:
        p.add_span_processor(BatchSpanProcessor(OTLPSpanExporter(
            endpoint=LANGSMITH_ENDPOINT, headers={"x-api-key": langsmith_key, "Langsmith-Project": PROJECT})))
    return p


def tracer() -> trace.Tracer:
    _configure()
    return (_provider or trace.NoOpTracerProvider()).get_tracer(PROJECT)


def _value(v):
    if isinstance(v, (bool, int, float, str)):
        return v[:MAX_TEXT] if isinstance(v, str) else v
    return json.dumps(v, default=str)[:MAX_TEXT]


def annotate(s, **attrs) -> None:
    """Set attributes on a span, skipping None; lists and dicts are stored as JSON text."""
    for k, v in attrs.items():
        if v is not None:
            s.set_attribute(k, _value(v))


@contextmanager
def span(name: str, kind: str = "CHAIN", **attrs):
    with tracer().start_as_current_span(name) as s:
        s.set_attribute("openinference.span.kind", kind)
        annotate(s, **attrs)
        yield s


def flush() -> None:
    if _provider is not None and hasattr(_provider, "force_flush"):
        _provider.force_flush()
