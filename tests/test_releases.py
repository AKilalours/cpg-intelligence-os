"""The Releases page (docs/decisions.md 135): each version's score across releases, numbered as dbt's
mart_eval_releases numbers them, and never a vendor or model name from a report body."""

from __future__ import annotations

import json

from fastapi.testclient import TestClient
from psycopg.types.json import Jsonb

from cpgos.api import app as api


def _report(conn, kind, code_version, created, body):
    conn.execute("INSERT INTO eval.report (kind, code_version, body, created_at) VALUES (%s, %s, %s, %s)",
                 (kind, code_version, Jsonb(body), created))


def test_releases_are_numbered_in_time_order_and_name_no_vendor(conn, db_url, monkeypatch):
    rate = lambda r: {"rate": r, "k": int(r * 100), "n": 100, "ci95": [r - 0.05, r + 0.05]}
    _report(conn, "routing_holdout", "b2", "2026-10-31", {"policy": "two-readers-1.2.0",
            "two_readers_only": {"accepted_correct": rate(0.99)},
            "third_reader": {"version": "invoice+anthropic:claude-sonnet@x"}})
    _report(conn, "routing_holdout", "b1", "2026-10-30", {"policy": "two-readers-1.1.0",
            "two_readers_only": {"accepted_correct": rate(0.98)}})
    _report(conn, "codes", "c1", "2026-11-06", {"reader": "LoRA Qwen/Qwen2.5-0.5B-Instruct", "data": "reasons-1.0.0",
                                               "heldout": {"macro_f1": 0.44, "n": 800}})
    _report(conn, "codes", "c1", "2026-11-06", {"reader": "hybrid NB + qwen2.5vl:7b", "data": "reasons-1.1.0",
                                               "heldout": {"macro_f1": 0.73, "n": 800}})
    monkeypatch.setenv("CPGOS_DATABASE_URL", db_url)
    r = TestClient(api.app).get("/api/releases").json()
    tracks = {t["kind"]: t for t in r["tracks"]}
    route = tracks["routing_holdout"]["releases"]
    assert [(x["release"], x["label"], x["value"]) for x in route] == [(1, "two-readers-1.1.0", 0.98), (2, "two-readers-1.2.0", 0.99)]
    assert [x["label"] for x in tracks["codes"]["releases"]] == [
        "fine-tuned small local model · data 1.0.0", "hybrid n-gram classifier + local model · data 1.1.0"]
    text = json.dumps(r).lower()
    assert not [w for w in ("claude", "anthropic", "openai", "qwen", "llama") if w in text]
