"""A stand-in for the brand's ERP, and a way to make it fail on purpose.

The stand-in is another system's ledger. It lives in its own schema, is reached only through its own role
and its own connection, and commits on its own: our transaction can never roll it back. Like many real ERPs,
it does not refuse a second posting with the same external reference by itself (``dedupe=False``), so a
sender that retries blindly after a lost response posts the same cash twice. ``dedupe=True`` is the kinder
ERP that does refuse; the sender must be correct against both.
"""

from __future__ import annotations

import random
from dataclasses import dataclass, field
from decimal import Decimal

import psycopg
from psycopg.types.json import Jsonb


class ERPError(Exception):
    """The call failed. Whether the ERP committed anything is NOT known from this alone."""


class Unavailable(ERPError):
    """Refused before anything was written."""


class LostResponse(ERPError):
    """The ERP committed, but the answer never arrived (timeout, dropped connection)."""


@dataclass(frozen=True)
class Entry:
    document_id: str
    external_ref: str
    kind: str
    invoice_number: str
    partner_id: int
    amount: Decimal


class StandinERP:
    def __init__(self, url: str, dedupe: bool = False):
        self.url, self.dedupe = url, dedupe
        self.conn = psycopg.connect(url, autocommit=True)
        self.conn.execute("SET ROLE cpgos_erp_standin")

    def close(self) -> None:
        self.conn.close()

    def lookup(self, external_ref: str) -> list[Entry]:
        rows = self.conn.execute(
            """SELECT document_id, external_ref, kind, invoice_number, partner_id, amount
               FROM erp_standin.journal_entry WHERE external_ref = %s ORDER BY document_id""",
            (external_ref,)).fetchall()
        return [Entry(*r) for r in rows]

    def post(self, payload: dict) -> str:
        """Post one journal entry and return its document number. Commits before returning."""
        ref, kind = payload["external_ref"], payload["kind"]
        with self.conn.transaction():
            if self.dedupe:
                self.conn.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (ref,))
                found = self.lookup(ref)
                if found:
                    return found[0].document_id
            original = None
            if kind == "reverse":
                originals = self.lookup(payload["reverses_external_ref"])
                if not originals:
                    raise Unavailable(f"nothing to reverse: {payload['reverses_external_ref']} is not posted")
                original = originals[0].document_id
            return self.conn.execute(
                """INSERT INTO erp_standin.journal_entry
                       (external_ref, kind, reverses_document_id, partner_id, invoice_number, amount, payload)
                   VALUES (%s, %s, %s, %s, %s, %s, %s) RETURNING document_id""",
                (ref, kind, original, payload["partner_id"], payload["invoice_number"],
                 Decimal(payload["amount"]), Jsonb(payload))).fetchone()[0]


@dataclass
class FaultyERP:
    """Wraps the stand-in and fails on purpose, from a seed, so a run can be repeated exactly.

    before: refuse before writing.  after: write, then lose the answer.  lookup: a lookup fails.
    """
    erp: StandinERP
    seed: int = 0
    before: float = 0.15
    after: float = 0.15
    lookup_fail: float = 0.05
    counts: dict = field(default_factory=lambda: {"before": 0, "after": 0, "lookup": 0})

    def __post_init__(self):
        self.rng = random.Random(self.seed)

    def lookup(self, external_ref: str) -> list[Entry]:
        if self.rng.random() < self.lookup_fail:
            self.counts["lookup"] += 1
            raise Unavailable("lookup timed out")
        return self.erp.lookup(external_ref)

    def post(self, payload: dict) -> str:
        if self.rng.random() < self.before:
            self.counts["before"] += 1
            raise Unavailable("ERP refused the call")
        doc = self.erp.post(payload)
        if self.rng.random() < self.after:
            self.counts["after"] += 1
            raise LostResponse("posted, but the answer was lost")
        return doc
