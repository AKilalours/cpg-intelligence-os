"""Tests run against a REAL Postgres, not mocks.

A migrated template database is built once per session; each test gets a
fresh copy, so tests never leak state into each other.
"""

from __future__ import annotations

import os
import uuid
from pathlib import Path

import psycopg
import pytest

from cpgos import config
from cpgos.db import DatabaseNotReady, migrate, wait_until_ready

def _admin_url() -> str:
    """Where tests create throwaway databases.

    Priority: CPGOS_TEST_ADMIN_URL, else the project database server from
    CPGOS_DATABASE_URL (.env) with the maintenance database `postgres`.
    Tests never touch the project database itself, only temporary ones.
    """
    explicit = config.get("CPGOS_TEST_ADMIN_URL")
    if explicit:
        return explicit
    url = config.get("CPGOS_DATABASE_URL")
    if url:
        base, _, query = url.partition("?")
        return base.rsplit("/", 1)[0] + "/postgres" + (f"?{query}" if query else "")
    return "postgresql://postgres@/postgres?host=/tmp"


ADMIN_URL = _admin_url()
FIXTURES = Path(__file__).parent / "fixtures"


def _url_for(dbname: str) -> str:
    base, _, query = ADMIN_URL.partition("?")
    base = base.rsplit("/", 1)[0]
    return f"{base}/{dbname}" + (f"?{query}" if query else "")


# The real spend ledger, and its state when the test session began. A test once wrote 220 fake spend rows into it
# (docs/decisions.md 139): every test now gets its own ledger, and the session fails if the real one changes.
from cpgos.llm import budget as _budget  # noqa: E402

REAL_LEDGER = _budget.LEDGER


def _ledger_state():
    return (REAL_LEDGER.stat().st_size, REAL_LEDGER.stat().st_mtime_ns) if REAL_LEDGER.exists() else None


_LEDGER_AT_START = _ledger_state()


def pytest_sessionfinish(session, exitstatus):
    if _ledger_state() != _LEDGER_AT_START:
        session.exitstatus = 1
        print(f"\nFAILED: tests changed the real spend ledger {REAL_LEDGER}; a test must never write it")


@pytest.fixture(autouse=True)
def _isolate_spend_ledger(tmp_path, monkeypatch):
    """No test may write the real spend ledger: each one gets a fresh, empty one."""
    monkeypatch.setattr(_budget, "LEDGER", tmp_path / "isolated_llm_spend.jsonl")


@pytest.fixture(autouse=True)
def _isolate_processed_data(tmp_path, monkeypatch):
    """No test may write into the real data/processed folder."""
    import cpgos.ingest.m5 as m5mod
    monkeypatch.setattr(m5mod, "PROCESSED_ROOT", tmp_path / "isolated_processed" / "m5")


@pytest.fixture(scope="session")
def template_db():
    # A database that is still starting up used to fail every database test at once
    # (114 errors, 2026-11-04). Wait for it, and fail once with a clear message if it never comes.
    try:
        wait_until_ready(ADMIN_URL, timeout=float(os.environ.get("CPGOS_TEST_DB_WAIT", "30")))
    except DatabaseNotReady as e:
        pytest.exit(str(e), returncode=3)
    name = f"cpgos_tmpl_{uuid.uuid4().hex[:8]}"
    with psycopg.connect(ADMIN_URL, autocommit=True) as admin:
        admin.execute(f'CREATE DATABASE "{name}"')
    with psycopg.connect(_url_for(name)) as c:
        migrate(c)
    yield name
    with psycopg.connect(ADMIN_URL, autocommit=True) as admin:
        admin.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')


@pytest.fixture
def db_url(template_db):
    name = f"cpgos_t_{uuid.uuid4().hex[:8]}"
    with psycopg.connect(ADMIN_URL, autocommit=True) as admin:
        admin.execute(f'CREATE DATABASE "{name}" TEMPLATE "{template_db}"')
    yield _url_for(name)
    with psycopg.connect(ADMIN_URL, autocommit=True) as admin:
        admin.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')


@pytest.fixture
def conn(db_url):
    with psycopg.connect(db_url, autocommit=True) as c:
        yield c
