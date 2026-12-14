"""No test may write the real spend ledger (docs/decisions.md 139). tests/test_llm.py's key-handling test wrote a
fake $0.0032 row into it on every run (220 rows, $0.704, counted by the budget check) because the ledger path was
bound as a default argument at import and could not be redirected."""

from __future__ import annotations

import httpx

from cpgos.llm import budget
from cpgos.llm.anthropic_provider import Anthropic
from cpgos.llm.base import LLMRequest
from tests.conftest import REAL_LEDGER


def test_inside_a_test_the_ledger_is_never_the_real_one():
    assert budget.LEDGER != REAL_LEDGER


def test_recording_spend_without_naming_a_ledger_goes_to_the_test_ledger():
    budget.record("claude-sonnet-5-5", 1500, 20, note="vision extraction")
    assert budget.LEDGER.is_file() and budget.spent() == budget.cost("claude-sonnet-5-5", 1500, 20)


def test_a_provider_made_with_no_ledger_records_into_the_test_ledger(monkeypatch):
    """The exact path that wrote the 220 rows: Anthropic() with no ledger, a fake 200 response."""
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test-not-real")
    monkeypatch.setattr(httpx, "post", lambda url, json, timeout, headers: httpx.Response(
        200, json={"model": "claude-sonnet-5-5", "content": [{"type": "text", "text": "{}"}],
                   "usage": {"input_tokens": 1500, "output_tokens": 20}}, request=httpx.Request("POST", url)))
    Anthropic().complete(LLMRequest(system="s", prompt="p"))
    assert len(budget.LEDGER.read_text().splitlines()) == 1
