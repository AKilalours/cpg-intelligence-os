"""A second remittance layout: fixed-width remittance advice (docs/decisions.md 142, docs/onboarding_walkthrough.md).

Many retailers and banks still send remittance as fixed-width text, one record per line. Each payment is a block:

    HKeHE                          ACH00600039         20140627USD+000000812856
    D0001INV-104233                +000000815356+000000000000+000000815356
    D0002                    DM    -            +000000002500-000000002500
    T000002+000000812856

H = header (partner, payment reference, date, currency, amount). D = one remittance line (invoice reference, reason
code, gross, deduction, net; a blank gross means a deduction-only line). T = trailer (line count, total of nets).
Amounts are signed cents. Example: "+000000812856" is $8,128.56.

Contract `remittance_fixed`, version 1.0.0:
- a D line that does not parse, or whose arithmetic is wrong (net != gross - deduction; a deduction-only line must
  have net = -deduction and a reason code), is quarantined with its violations; the rest of its payment still loads;
- a trailer whose count or total disagrees with the block, a header amount that disagrees with the trailer, an
  unknown partner, or a block with no trailer rejects the whole file: nothing loads;
- a file already loaded (same sha256) or a payment reference already on file is not loaded twice.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal

import psycopg
from psycopg.types.json import Jsonb

from cpgos import db

CONTRACT, CONTRACT_VERSION, DATASET_KEY = "remittance_fixed", "1.0.0", "remittance_fixed"

# (name, start, end) per record type, zero-based, end exclusive
H = (("partner", 1, 31), ("reference", 31, 51), ("date", 51, 59), ("currency", 59, 62), ("amount", 62, 75))
D = (("line", 1, 5), ("ref", 5, 25), ("code", 25, 31), ("gross", 31, 44), ("deduction", 44, 57), ("net", 57, 70))
T = (("count", 1, 7), ("total", 7, 20))
AMOUNT_WIDTH = 13


class Rejected(Exception):
    """The whole file is refused; nothing was loaded."""


def cents(v: Decimal | None) -> str:
    if v is None:
        return "-" + " " * (AMOUNT_WIDTH - 1)
    c = int((v * 100).to_integral_value())
    return ("+" if c >= 0 else "-") + f"{abs(c):0{AMOUNT_WIDTH - 1}d}"


def amount(s: str) -> Decimal | None:
    s = s.rstrip()
    if s in ("", "-"):
        return None
    if s[0] not in "+-" or not s[1:].isdigit() or len(s) != AMOUNT_WIDTH:
        raise ValueError(f"amount {s!r} is not a sign and {AMOUNT_WIDTH - 1} digits")
    return Decimal(int(s[1:]) * (-1 if s[0] == "-" else 1)) / 100


def _cut(line: str, spec) -> dict:
    return {k: line[a:b] for k, a, b in spec}


# ---------- writing (used to make a file from simulated payments, and by the tests) ----------

def write(conn: psycopg.Connection, payment_ids: list[int]) -> str:
    out = []
    for pid in payment_ids:
        partner, ref, d, cur, amt = conn.execute(
            """SELECT t.name, p.payment_reference, p.payment_date, p.currency, p.amount
               FROM payment p JOIN trading_partner t USING (partner_id) WHERE p.payment_id = %s""", (pid,)).fetchone()
        out.append(f"H{partner:<30}{ref:<20}{d:%Y%m%d}{cur}{cents(amt)}")
        lines = conn.execute("""SELECT line_number, coalesce(raw_invoice_ref, ''), coalesce(raw_code, ''), gross_amount,
                                       deduction_amount, net_amount FROM remittance_line
                                WHERE payment_id = %s ORDER BY line_number""", (pid,)).fetchall()
        for n, r, code, g, ded, net in lines:
            out.append(f"D{n:04d}{r:<20}{code:<6}{cents(g)}{cents(ded)}{cents(net)}")
        out.append(f"T{len(lines):06d}{cents(sum((x[5] for x in lines), Decimal(0)))}")
    return "\n".join(out) + "\n"


# ---------- reading ----------

@dataclass
class Block:
    header: dict
    lines: list[dict] = field(default_factory=list)          # parsed, valid D lines
    bad: list[dict] = field(default_factory=list)            # {"row": n, "raw": text, "violations": [...]}


def _detail(raw: str) -> tuple[dict | None, list[str]]:
    f = _cut(raw.ljust(70), D)
    v: list[str] = []
    try:
        line = int(f["line"])
    except ValueError:
        return None, [f"line number {f['line']!r} is not a number"]
    try:
        g, ded, net = amount(f["gross"]), amount(f["deduction"]), amount(f["net"])
    except ValueError as e:
        return None, [str(e)]
    code, ref = f["code"].strip() or None, f["ref"].strip() or None
    if ded is None or net is None:
        v.append("deduction and net are required")
    elif g is not None and g - ded != net:
        v.append(f"net {net} is not gross {g} minus deduction {ded}")
    elif g is None and (net != -ded or code is None):
        v.append("a deduction-only line needs a reason code and net = -deduction")
    if v:
        return None, v
    return {"line": line, "ref": ref, "code": code, "gross": g, "deduction": ded, "net": net}, []


def parse(text: str) -> list[Block]:
    """Blocks with their valid and quarantined lines. Raises Rejected for any file-level fault."""
    blocks: list[Block] = []
    cur: Block | None = None
    count = 0
    for n, raw in enumerate(text.splitlines(), start=1):
        if not raw.strip():
            continue
        kind = raw[0]
        if kind == "H":
            if cur is not None:
                raise Rejected(f"row {n}: a new payment starts before the last one's trailer")
            h = _cut(raw.ljust(75), H)
            try:
                hd = {"partner": h["partner"].strip(), "reference": h["reference"].strip(),
                      "date": datetime.strptime(h["date"], "%Y%m%d").date(), "currency": h["currency"],
                      "amount": amount(h["amount"]), "row": n}
            except ValueError as e:
                raise Rejected(f"row {n}: header does not parse ({e})") from e
            cur, count = Block(hd), 0
        elif kind == "D":
            if cur is None:
                raise Rejected(f"row {n}: a line outside any payment")
            count += 1
            d, v = _detail(raw)
            if d is None:
                cur.bad.append({"row": n, "raw": raw, "violations": v})
            else:
                cur.lines.append(d)
        elif kind == "T":
            if cur is None:
                raise Rejected(f"row {n}: a trailer outside any payment")
            t = _cut(raw.ljust(20), T)
            try:
                want_count, want_total = int(t["count"]), amount(t["total"])
            except ValueError as e:
                raise Rejected(f"row {n}: trailer does not parse ({e})") from e
            if want_count != count:
                raise Rejected(f"row {n}: trailer says {want_count} lines, the payment has {count}")
            # The total is checked against every line, quarantined ones included (their net as written, when readable).
            total = sum((d["net"] for d in cur.lines), Decimal(0)) + sum(
                (_net_as_written(b["raw"]) for b in cur.bad), Decimal(0))
            if want_total != total:
                raise Rejected(f"row {n}: trailer total {want_total} does not equal the lines' {total}")
            if cur.header["amount"] != want_total:
                raise Rejected(f"row {n}: header amount {cur.header['amount']} does not equal the trailer's {want_total}")
            blocks.append(cur)
            cur = None
        else:
            raise Rejected(f"row {n}: unknown record type {kind!r}")
    if cur is not None:
        raise Rejected("the last payment has no trailer")
    return blocks


def _net_as_written(raw: str) -> Decimal:
    try:
        return amount(_cut(raw.ljust(70), D)["net"]) or Decimal(0)
    except ValueError:
        return Decimal(0)


# ---------- loading ----------

def load(conn: psycopg.Connection, text: str, file_name: str, origin: str = "real_anchored_generated") -> dict:
    """Validate and load one file in one transaction. Returns what happened; a rejected file loads nothing."""
    sha = hashlib.sha256(text.encode()).hexdigest()
    with conn.transaction():
        dv = conn.execute("""INSERT INTO dataset_version (dataset_key, file_name, sha256, license, data_origin)
                             VALUES (%s, %s, %s, 'simulated remittance in a fixed-width layout', %s)
                             ON CONFLICT (dataset_key, sha256) DO NOTHING RETURNING dataset_version_id""",
                          (DATASET_KEY, file_name, sha, origin)).fetchone()
        if dv is None:                                    # these exact bytes were seen before: say how that went
            prior = conn.execute("""SELECT r.status FROM ingestion_run r JOIN dataset_version v USING (dataset_version_id)
                                    WHERE v.dataset_key = %s AND v.sha256 = %s ORDER BY r.run_id DESC LIMIT 1""",
                                 (DATASET_KEY, sha)).fetchone()
            # A copy still loading in another worker is not a rejection (decision 150; same fix as load_bank_file).
            status = {"succeeded": "already_loaded", "running": "being_loaded"}.get(prior[0] if prior else "",
                                                                                   "previously_rejected")
            return {"status": status, "sha256": sha, "payments": 0, "lines": 0, "quarantined": 0}
        dv = dv[0]
        run = conn.execute("""INSERT INTO ingestion_run (dataset_version_id, contract_name, contract_version, code_version,
                                                         status, scope)
                              VALUES (%s, %s, %s, %s, 'running', %s) RETURNING run_id""",
                           (dv, CONTRACT, CONTRACT_VERSION, db.code_version(), Jsonb({"file": file_name}))).fetchone()[0]
    try:
        blocks = parse(text)
        partners = {}
        for b in blocks:
            name = b.header["partner"]
            if name not in partners:
                r = conn.execute("SELECT partner_id FROM trading_partner WHERE name = %s", (name,)).fetchone()
                if r is None:
                    raise Rejected(f"row {b.header['row']}: unknown partner {name!r}")
                partners[name] = r[0]
    except Rejected as e:
        _finish(conn, run, "rejected", sum(1 for x in text.splitlines() if x.strip()), 0, 0, str(e))
        return {"status": "rejected", "reason": str(e), "run_id": run, "payments": 0, "lines": 0, "quarantined": 0}

    loaded = lines = bad = skipped = 0
    with conn.transaction():
        doc = conn.execute("""INSERT INTO source_document (sha256, source_type, storage_key, mime_type, dataset_version_id,
                                                           ingestion_status)
                              VALUES (%s, 'remittance_advice', %s, 'text/plain', %s, 'validated')
                              ON CONFLICT (sha256) DO UPDATE SET ingestion_status = EXCLUDED.ingestion_status
                              RETURNING source_document_id""", (sha, file_name, dv)).fetchone()[0]
        for b in blocks:
            h = b.header
            pid = conn.execute("""INSERT INTO payment (partner_id, payment_reference, payment_date, currency, amount,
                                                       source_document_id, dataset_version_id)
                                  VALUES (%s, %s, %s, %s, %s, %s, %s)
                                  ON CONFLICT (partner_id, payment_reference) DO NOTHING RETURNING payment_id""",
                               (partners[h["partner"]], h["reference"], h["date"], h["currency"], h["amount"], doc, dv)
                               ).fetchone()
            if pid is None:
                skipped += 1
                continue
            loaded += 1
            for d in b.lines:
                conn.execute("""INSERT INTO remittance_line (payment_id, line_number, raw_invoice_ref, raw_code,
                                                             gross_amount, deduction_amount, net_amount)
                                VALUES (%s, %s, %s, %s, %s, %s, %s)""",
                             (pid[0], d["line"], d["ref"], d["code"], d["gross"], d["deduction"], d["net"]))
                lines += 1
            for q in b.bad:
                conn.execute("INSERT INTO quarantined_row (run_id, row_number, raw, violations) VALUES (%s, %s, %s, %s)",
                             (run, q["row"], Jsonb({"line": q["raw"], "payment": h["reference"]}), Jsonb(q["violations"])))
                bad += 1
    _finish(conn, run, "succeeded", lines + bad, lines, bad, None)
    return {"status": "loaded", "run_id": run, "payments": loaded, "already_on_file": skipped, "lines": lines,
            "quarantined": bad}


def _finish(conn, run, status, rows_in, loaded, quarantined, reason) -> None:
    with conn.transaction():
        conn.execute("""UPDATE ingestion_run SET status = %s, rows_in = %s, rows_loaded = %s, rows_quarantined = %s,
                               failure_reason = %s, finished_at = now() WHERE run_id = %s""",
                     (status, rows_in, loaded, quarantined, reason, run))

