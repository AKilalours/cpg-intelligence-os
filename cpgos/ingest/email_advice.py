"""Remittance advice that arrives by email (docs/decisions.md, "Cash from the bank, remittance from email").

A payer emails what a payment was for: a short body naming the payment, and a CSV with one row per invoice or
deduction. Example body:

    Payment reference: ACH00600039
    Total: 8128.56

and remittance.csv:

    invoice,reason_code,gross,deduction,net
    INV-104233,,8153.56,0.00,8153.56
    ,DM,,25.00,-25.00

Email is also how payment fraud arrives, so an advice is held for a person, never used, when any of these is true:
- the receiving mail server did not record a DMARC pass for the sender;
- the sender's domain is not on file for a trading partner (a look-alike such as kehe-remit.co is not kehe.com);
- it asks to change where money goes (new bank, account or routing details): a person confirms by phone, using a
  number already on file, never one in the email;
- a line's arithmetic is wrong, or the lines do not add up to the stated total.
Contract `remittance_email`, version 1.0.0.
"""

from __future__ import annotations

import csv
import io
import re
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from email import policy
from email.message import EmailMessage
from email.parser import BytesParser

CONTRACT, CONTRACT_VERSION = "remittance_email", "1.0.0"
COLUMNS = ["invoice", "reason_code", "gross", "deduction", "net"]

_BANK_CHANGE = re.compile(
    r"\b(new|updated?|chang(e|ed|ing))\b[^.\n]{0,40}\b(bank|banking|account|routing|remit[- ]?to|payment details)\b"
    r"|\brouting number\b|\bwire (instructions|details)\b", re.I)


@dataclass
class Advice:
    sender: str
    domain: str
    payment_reference: str | None = None
    total: Decimal | None = None
    lines: list[dict] = field(default_factory=list)
    holds: list[str] = field(default_factory=list)


def _money(s: str) -> Decimal | None:
    s = (s or "").strip()
    if not s:
        return None
    try:
        v = Decimal(s)
    except InvalidOperation as e:
        raise ValueError(f"{s!r} is not an amount") from e
    if v != v.quantize(Decimal("0.01")):
        raise ValueError(f"{s!r} has more than two decimals")
    return v.quantize(Decimal("0.01"))


def parse(raw: bytes) -> Advice:
    msg = BytesParser(policy=policy.default).parsebytes(raw)
    frm = msg["From"]
    addr = frm.addresses[0].addr_spec.lower() if frm and frm.addresses else ""
    a = Advice(addr, addr.rpartition("@")[2])
    if not addr:
        a.holds.append("no sender address")
    auth = " ".join(str(h) for h in (msg.get_all("Authentication-Results") or [])).lower()
    if "dmarc=pass" not in auth:
        a.holds.append("the mail server did not record a DMARC pass for this sender")
    body_part = msg.get_body(("plain",))
    body = body_part.get_content() if body_part is not None else ""
    if _BANK_CHANGE.search(body) or _BANK_CHANGE.search(str(msg["Subject"] or "")):
        a.holds.append("asks to change bank or payment details: confirm by phone using a number already on file")
    m = re.search(r"^\s*payment reference:\s*(\S+)\s*$", body, re.I | re.M)
    t = re.search(r"^\s*total:\s*\$?([0-9,]+\.\d{2})\s*$", body, re.I | re.M)
    a.payment_reference = m.group(1) if m else None
    try:
        a.total = _money(t.group(1).replace(",", "")) if t else None
    except ValueError:
        a.total = None
    if a.payment_reference is None or a.total is None:
        a.holds.append("the body does not state a payment reference and a total")
    files = [p for p in msg.iter_attachments() if (p.get_filename() or "").lower().endswith(".csv")]
    if len(files) != 1:
        a.holds.append(f"expected one CSV attachment, found {len(files)}")
        return a
    text = files[0].get_content()
    text = text.decode("utf-8-sig") if isinstance(text, bytes) else text.lstrip("﻿")
    rows = list(csv.DictReader(io.StringIO(text)))
    if not rows:
        a.holds.append("the CSV has no rows")
        return a
    if [c.strip().lower() for c in rows[0].keys()] != COLUMNS:
        a.holds.append(f"the CSV columns are not {','.join(COLUMNS)}")
        return a
    for n, r in enumerate(rows, start=1):
        try:
            g, d, net = _money(r["gross"]), _money(r["deduction"]) or Decimal("0.00"), _money(r["net"])
        except ValueError as e:
            a.holds.append(f"row {n}: {e}")
            continue
        code, ref = (r["reason_code"] or "").strip() or None, (r["invoice"] or "").strip() or None
        if net is None:
            a.holds.append(f"row {n}: no net amount")
        elif g is not None and g - d != net:
            a.holds.append(f"row {n}: net {net} is not gross {g} minus deduction {d}")
        elif g is None and (net != -d or code is None):
            a.holds.append(f"row {n}: a deduction-only row needs a reason code and net = -deduction")
        else:
            a.lines.append({"line": n, "ref": ref, "code": code, "gross": g, "deduction": d, "net": net})
    if a.total is not None and len(a.lines) == len(rows) and sum((x["net"] for x in a.lines), Decimal(0)) != a.total:
        a.holds.append(f"the rows add up to {sum((x['net'] for x in a.lines), Decimal(0))}, not the stated {a.total}")
    return a


# ---------- writing (used to turn simulated payments into emails, and by the tests) ----------

def write(sender: str, payment_reference: str, lines: list[dict], *, dmarc: bool = True, note: str = "") -> bytes:
    """lines: dicts with ref, code, gross, deduction, net (Decimal or None)."""
    m = EmailMessage()
    m["From"] = f"Remittance <{sender}>"
    m["To"] = "ar@brandco.example"
    m["Subject"] = f"Remittance advice {payment_reference}"
    m["Authentication-Results"] = (f"mx.brandco.example; dmarc={'pass' if dmarc else 'fail'} "
                                   f"header.from={sender.rpartition('@')[2]}")
    total = sum((x["net"] for x in lines), Decimal(0))
    m.set_content(f"Payment reference: {payment_reference}\nTotal: {total:.2f}\n" + (f"\n{note}\n" if note else ""))
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(COLUMNS)
    for x in lines:
        w.writerow([x["ref"] or "", x["code"] or "", "" if x["gross"] is None else f"{x['gross']:.2f}",
                    f"{x['deduction']:.2f}", f"{x['net']:.2f}"])
    m.add_attachment(buf.getvalue().encode(), maintype="text", subtype="csv", filename="remittance.csv")
    return bytes(m)
