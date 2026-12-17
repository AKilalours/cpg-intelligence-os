"""The live upload-to-match flow: one invoice image in, a saved match to a payment out.

Analogy: a mailroom clerk opens an envelope, reads the invoice (tier 1: OCR + the learned rules), files it, and
checks the bank's remittance for the payment that pays it (the cash-application engine). Nothing here is a
second, simpler copy of those steps: it calls the same rules, router and engine the measured results come from.

What is different from the local app, and why:
- Free path only. Tier 1 runs on the server; the model tiers (cpgos.documents.cascade) do not, because the
  hosted one costs money per page. Fields tier 1 leaves blank stay blank, and a person can type them.
- A small ledger of its own. The ledger is one invoice (the upload) against the published, simulated remittance
  (cpgos/live_samples.json) plus payment lines the visitor adds for that upload. A run never sees another
  visitor's upload, so results are reproducible and nobody's invoice is shown to anyone else.
- Least privilege. Every statement runs as the cpgos_live role (migration 0027), which can write live.* only.
- The image is never stored: only its hash, its size, and what was read from it. Results expire after 7 days.
"""

from __future__ import annotations

import hashlib
import hmac
import io
import json
import re
import secrets
import time
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path

import psycopg
from psycopg.types.json import Jsonb
from PIL import Image

from cpgos.documents import layout, ocr, rules
from cpgos.documents import normalize as nz
from cpgos.finance import cashapp

FLOW_VERSION = "live-1.0.0"
# The Tesseract series that the measured tier-1 numbers and the samples' accepted values were read with.
# OCR output changes between Tesseract releases, so a server on another series is not the system that was
# measured: on 5.3.0 one sample's invoice number was not read at all (decision 145, fix of 2026-12-16).
# deploy/live/Dockerfile refuses to build unless its Tesseract is on this series.
OCR_SERIES = "5.5"
ROLE = "cpgos_live"
SAMPLES_PATH = Path(__file__).resolve().parent / "live_samples.json"

MAX_BYTES = 3_000_000                 # a 300 dpi letter page saved as JPEG is well under this
MAX_PIXELS = 16_000_000               # checked before decoding, so a tiny file cannot expand into gigabytes
MAX_SIDE = 6_000
MIN_SIDE = 300                        # smaller than this, OCR has nothing to read
MAGIC = {b"\x89PNG\r\n\x1a\n": ("image/png", "PNG"), b"\xff\xd8\xff": ("image/jpeg", "JPEG")}

REQUIRED = ("invoice_number", "invoice_date", "total")    # what the ledger needs before matching (invoice table)
EDITABLE = REQUIRED + ("currency",)
PARTNER = 1                           # every live payment comes from one simulated payer
INVOICE_ID = 1                        # the upload is the only invoice in its run
KEEP_UPLOADS = 500                    # older uploads are deleted first, whatever their expiry
MAX_VISITOR_PAYMENTS = 10
MAX_AMOUNT = Decimal("10000000")
MAX_REF = 40


class Rejected(ValueError):
    """A request the flow refuses, with a message a visitor can act on."""

    def __init__(self, code: str, message: str, status: int = 400):
        super().__init__(message)
        self.code, self.message, self.status = code, message, status


# ---------------------------------------------------------------- the image

@dataclass
class CheckedImage:
    image: Image.Image
    mime_type: str
    sha256: str
    byte_size: int


def check_image(data: bytes) -> CheckedImage:
    """Accept a PNG or JPEG page of sane size, or refuse with the reason. Decides by the bytes, never by a
    file name or a declared type, and reads the size from the header before decoding any pixels."""
    if not data:
        raise Rejected("empty", "The file is empty.")
    if len(data) > MAX_BYTES:
        raise Rejected("too_large", f"The file is larger than {MAX_BYTES // 1_000_000} MB.", 413)
    kind = next((v for k, v in MAGIC.items() if data.startswith(k)), None)
    if kind is None:
        raise Rejected("type", "Only PNG and JPEG images can be read.", 415)
    mime, fmt = kind
    try:
        im = Image.open(io.BytesIO(data))
    except Exception:
        raise Rejected("unreadable", "The image could not be opened.") from None
    if im.format != fmt:
        raise Rejected("type", "The file's contents do not match its image type.", 415)
    w, h = im.size
    if w * h > MAX_PIXELS or max(w, h) > MAX_SIDE:
        raise Rejected("too_many_pixels", "The image has too many pixels. A page at 300 dpi or less is enough.", 413)
    if min(w, h) < MIN_SIDE:
        raise Rejected("too_small", "The image is too small to read.")
    try:
        im.load()
    except Exception:
        raise Rejected("unreadable", "The image is damaged and could not be read.") from None
    return CheckedImage(im, mime, hashlib.sha256(data).hexdigest(), len(data))


# ---------------------------------------------------------------- reading (tier 1)

@dataclass
class Reading:
    extractions: list[rules.Extraction]
    layout_key: str | None
    layout_distance: float | None
    seconds: float


def read_invoice(img: Image.Image, model: rules.RulesModel, router: layout.Router | None,
                 timeout: float | None = None) -> Reading:
    """Route the page to a known layout (or none), OCR it, and apply the learned rules: the measured tier 1.
    The page is turned grey first, as layout.load_image does for every document the router was trained on."""
    t0 = time.monotonic()
    img = img.convert("L")
    key, dist = None, None
    if router is not None:
        key, dist, _ = router.route(img)
    words = ocr.run_tesseract(img, timeout=timeout)
    return Reading(rules.extract(model, key, words), key, dist, round(time.monotonic() - t0, 2))


def ocr_series(version: str) -> str:
    """'5.5.4', 'v5.5.0' or an engine id like 'tesseract-5.3.0-psm3-x2' -> '5.5' / '5.3'."""
    m = re.search(r"(\d+)\.(\d+)\.\d+", version)
    if not m:
        raise ValueError(f"no Tesseract version in {version!r}")
    return f"{m.group(1)}.{m.group(2)}"


def ocr_problem(version: str) -> str | None:
    """None when this Tesseract is the series the numbers were measured with, else what is wrong."""
    got = ocr_series(version)
    if got == OCR_SERIES:
        return None
    return (f"Tesseract {got} reads differently from {OCR_SERIES}, the version the measured numbers and the "
            f"sample answers come from")


def live_problems(status: dict) -> list[str]:
    """What is wrong with a running live server, from its /live/status alone (no uploads). Empty when fine.

    Example: {"ocr": "tesseract-5.3.0-psm3-x2", ...} with no "ocr_expected" is a server still on code from before
    the OCR check existed, reading with Tesseract 5.3: two problems.
    """
    out = []
    if "ocr" not in status:
        return ["the server's status has no OCR engine: not the live API, or a much older one"]
    problem = ocr_problem(status["ocr"])
    if problem:
        out.append(f"the server's {problem}")
    if "ocr_expected" not in status:
        out.append("the server runs code from before the OCR check (decision 145 fix): it has not been redeployed")
    if not status.get("commit"):
        out.append("the server does not report which commit it runs: it has not been redeployed since that was added")
    return out


def extractor_version(rules_model_id: int, layout_model_id: int | None) -> str:
    return f"{rules.RULES_VERSION}+model{rules_model_id}+layout{layout_model_id or 'none'}+{ocr.engine_id()}"


# ---------------------------------------------------------------- matching

def invoice_values(read: dict[str, str | None], typed: dict[str, str | None]) -> dict:
    """The values the ledger gets: what a person typed wins over what was read. A missing total falls back
    to the amount due (FATURA prints one or the other on some layouts), and says so."""
    v = {f: typed.get(f) if typed.get(f) is not None else read.get(f) for f in set(read) | set(typed)}
    out = {"invoice_number": v.get("invoice_number"), "invoice_date": v.get("invoice_date"),
           "total": v.get("total"), "currency": v.get("currency"), "total_from": "total"}
    if out["total"] is None and v.get("amount_due") is not None:
        out["total"], out["total_from"] = v["amount_due"], "amount_due"
    out["missing"] = [f for f in REQUIRED if out[f] is None]
    return out


def match_invoice(inv: dict, payment_lines: list[tuple]) -> tuple[str, list[cashapp.Match]]:
    """Run the real engine on one invoice and the given payment lines. Returns the run's status and the lines
    the engine tied to this invoice, best first. payment_lines are shaped like cashapp._load's rows."""
    if inv["missing"]:
        return "needs_fields", []
    invoices = [(INVOICE_ID, inv["invoice_number"], PARTNER, date.fromisoformat(inv["invoice_date"]),
                 Decimal(inv["total"]))]
    ms = [m for m in cashapp.match_lines(payment_lines, invoices) if m.invoice_id == INVOICE_ID]
    ms.sort(key=lambda m: (m.decision != "auto", -m.confidence, m.remittance_line_id))
    status = "matched" if any(m.decision == "auto" for m in ms) else "review" if ms else "unmatched"
    return status, ms


# ---------------------------------------------------------------- storage

def as_live(conn: psycopg.Connection) -> None:
    """Call inside a transaction: the rest of it runs with the live role's rights only."""
    conn.execute(f"SET LOCAL ROLE {ROLE}")


_models: dict = {}


def load_models(conn: psycopg.Connection):
    """(rules id, rules model, layout id or None, router or None), cached until a newer model is seeded."""
    rid = conn.execute("SELECT max(rules_model_id) FROM rules_model").fetchone()[0]
    lid = conn.execute("SELECT max(layout_model_id) FROM layout_model").fetchone()[0]
    if rid is None:
        raise LookupError("no rules model in this database; run: make live-seed")
    if _models.get("ids") != (rid, lid):
        _, model = rules.load_model(conn, rid)
        router = layout.load(conn, lid)[1] if lid is not None else None
        _models.update(ids=(rid, lid), value=(rid, model, lid, router))
    return _models["value"]


def samples() -> dict:
    return json.loads(SAMPLES_PATH.read_text())


def _sha(s: str) -> str:
    return hashlib.sha256(s.encode()).hexdigest()


def purge(conn: psycopg.Connection) -> int:
    """Delete expired uploads, then any beyond the newest KEEP_UPLOADS. Their fields, payments and runs go too."""
    n = conn.execute("DELETE FROM live.upload WHERE expires_at < now()").rowcount
    n += conn.execute("""DELETE FROM live.upload WHERE upload_id <= (
                             SELECT upload_id FROM live.upload ORDER BY upload_id DESC OFFSET %s LIMIT 1)""",
                      (KEEP_UPLOADS,)).rowcount
    return n


def save_upload(conn: psycopg.Connection, checked: CheckedImage, reading: Reading, ids: tuple[int, int | None],
                sample_key: str | None) -> tuple[int, str]:
    """Store one read invoice. Returns its id and the key that opens it (shown once, stored only as a hash)."""
    token = secrets.token_urlsafe(24)
    rid, lid = ids
    w, h = checked.image.size
    uid = conn.execute(
        """INSERT INTO live.upload (token_sha256, image_sha256, mime_type, byte_size, width, height, sample_key,
                                    layout_key, layout_distance, layout_model_id, rules_model_id, extractor_version,
                                    read_seconds)
           VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s) RETURNING upload_id""",
        (_sha(token), checked.sha256, checked.mime_type, checked.byte_size, w, h, sample_key, reading.layout_key,
         None if reading.layout_distance is None else round(float(reading.layout_distance), 5), lid, rid,
         extractor_version(rid, lid), reading.seconds)).fetchone()[0]
    for e in reading.extractions:
        conn.execute(
            """INSERT INTO live.field (upload_id, field_name, source, value, raw_text, bbox, path, signals)
               VALUES (%s, %s, 'rules', %s, %s, %s, %s, %s)""",
            (uid, e.field_name, e.value, (e.raw_text or None) and e.raw_text[:500], Jsonb(e.bbox) if e.bbox else None,
             e.path, Jsonb(e.signals)))
    return uid, token


def opens(conn: psycopg.Connection, upload_id: int, token: str | None) -> bool:
    """True only for the right key on an unexpired upload. A wrong key and a missing upload look the same."""
    row = conn.execute("SELECT token_sha256 FROM live.upload WHERE upload_id = %s AND expires_at >= now()",
                       (upload_id,)).fetchone()
    return bool(row and token and hmac.compare_digest(row[0], _sha(token)))


def _fields(conn, upload_id: int) -> tuple[dict, dict]:
    read, typed = {}, {}
    for f, src, v in conn.execute("SELECT field_name, source, value FROM live.field WHERE upload_id = %s",
                                  (upload_id,)):
        (read if src == "rules" else typed)[f] = v
    return read, typed


def _payment_lines(conn, upload_id: int) -> list[tuple]:
    return conn.execute(
        """SELECT payment_line_id, payment_date, net_amount, raw_invoice_ref, %s, gross_amount, deduction_amount,
                  raw_code
           FROM live.payment WHERE source = 'sample' OR upload_id = %s
           ORDER BY payment_date, payment_line_id""", (PARTNER, upload_id)).fetchall()


def run_match(conn: psycopg.Connection, upload_id: int) -> str:
    """Match the upload's current values against the payments it may see, and save the run."""
    inv = invoice_values(*_fields(conn, upload_id))
    status, ms = match_invoice(inv, _payment_lines(conn, upload_id))
    run = conn.execute("""INSERT INTO live.match_run (upload_id, status, engine_version, invoice)
                          VALUES (%s, %s, %s, %s) RETURNING match_run_id""",
                       (upload_id, status, cashapp.ENGINE_VERSION, Jsonb(inv))).fetchone()[0]
    for m in ms:
        conn.execute("""INSERT INTO live.match (match_run_id, payment_line_id, decision, method, confidence,
                                                applied_amount, explanation)
                        VALUES (%s, %s, %s, %s, %s, %s, %s)""",
                     (run, m.remittance_line_id, m.decision, m.method, round(m.confidence, 4), m.amount,
                      Jsonb(m.explanation)))
    return status


def _money(raw, name: str, allow_zero: bool = False) -> Decimal:
    try:
        d = Decimal(str(raw).strip().replace(",", ""))
    except (InvalidOperation, ValueError):
        raise Rejected("amount", f"{name} must be a number like 1250.00.") from None
    if not d.is_finite() or d.as_tuple().exponent < -2 or d < 0 or (d == 0 and not allow_zero) or d > MAX_AMOUNT:
        raise Rejected("amount", f"{name} must be between 0.01 and {MAX_AMOUNT:,.0f}, with at most two decimals.")
    return d.quantize(Decimal("0.01"))


def add_payment(conn: psycopg.Connection, upload_id: int, amount, reference: str | None, payment_date: date,
                deduction=0, code: str | None = None) -> None:
    """A payment line the visitor expects for this upload. Visible to this upload's runs only."""
    n = conn.execute("SELECT count(*) FROM live.payment WHERE upload_id = %s", (upload_id,)).fetchone()[0]
    if n >= MAX_VISITOR_PAYMENTS:
        raise Rejected("limit", f"An invoice can have at most {MAX_VISITOR_PAYMENTS} added payments.", 429)
    gross = _money(amount, "Amount")
    ded = _money(deduction or 0, "Deduction", allow_zero=True)
    if ded >= gross:
        raise Rejected("amount", "The deduction must be less than the amount.")
    ref = (reference or "").strip() or None
    if ref is not None and (len(ref) > MAX_REF or not all(c.isalnum() or c in " /-._#" for c in ref)):
        raise Rejected("reference", f"The reference can have up to {MAX_REF} letters, digits and / - . _ #.")
    code = (code or "").strip()[:40] or None
    if not (date(1990, 1, 1) <= payment_date <= date(2100, 1, 1)):
        raise Rejected("date", "The payment date must be between 1990 and 2100.")
    conn.execute("""INSERT INTO live.payment (source, upload_id, payment_date, gross_amount, deduction_amount,
                                              net_amount, raw_invoice_ref, raw_code)
                    VALUES ('visitor', %s, %s, %s, %s, %s, %s, %s)""",
                 (upload_id, payment_date, gross, ded, gross - ded, ref, code))


def correct_field(conn: psycopg.Connection, upload_id: int, field_name: str, value: str) -> str:
    """A person types a value tier 1 missed or misread. It is typed by the same code as every reading."""
    if field_name not in EDITABLE:
        raise Rejected("field", f"Only {', '.join(EDITABLE)} can be typed in.")
    raw = (value or "").strip()
    if not raw or len(raw) > 80:
        raise Rejected("value", "Type a value of up to 80 characters.")
    typed = nz.normalize_field(field_name, raw)
    if typed is None:
        raise Rejected("value", f"That could not be read as a {nz.FIELD_TYPES[field_name]}.")
    conn.execute("DELETE FROM live.field WHERE upload_id = %s AND field_name = %s AND source = 'person'",
                 (upload_id, field_name))
    conn.execute("""INSERT INTO live.field (upload_id, field_name, source, value, raw_text)
                    VALUES (%s, %s, 'person', %s, %s)""", (upload_id, field_name, typed, raw))
    return typed


def _iso(d):
    return d.isoformat() if d is not None else None


def result(conn: psycopg.Connection, upload_id: int) -> dict:
    """Everything saved about one upload, as the page shows it."""
    u = conn.execute(
        """SELECT upload_id, sample_key, mime_type, byte_size, width, height, layout_key, layout_distance,
                  layout_model_id, rules_model_id, extractor_version, read_seconds, created_at, expires_at
           FROM live.upload WHERE upload_id = %s""", (upload_id,)).fetchone()
    if u is None:
        raise LookupError(upload_id)
    fields = {f: {"field": f, "kind": k, "value": None, "source": None, "read": None, "raw_text": None,
                  "bbox": None, "path": None} for f, k in nz.FIELD_TYPES.items()}
    for f, src, v, raw, bbox, path in conn.execute(
            """SELECT field_name, source, value, raw_text, bbox, path FROM live.field WHERE upload_id = %s
               ORDER BY source DESC""", (upload_id,)):          # 'rules' first, then 'person' over it
        row = fields.setdefault(f, {"field": f, "kind": nz.FIELD_TYPES.get(f, "text"), "value": None, "source": None,
                                    "read": None, "raw_text": None, "bbox": None, "path": None})
        if src == "rules":
            row.update(read=v, raw_text=raw, bbox=bbox, path=path)
            if v is not None:
                row.update(value=v, source="rules")
        elif v is not None:
            row.update(value=v, source="person")
    run = conn.execute("""SELECT match_run_id, status, engine_version, invoice, created_at FROM live.match_run
                          WHERE upload_id = %s ORDER BY match_run_id DESC LIMIT 1""", (upload_id,)).fetchone()
    runs = conn.execute("SELECT count(*) FROM live.match_run WHERE upload_id = %s", (upload_id,)).fetchone()[0]
    payments = []
    if run:
        for r in conn.execute(
                """SELECT p.payment_line_id, p.source, p.sample_key, p.payment_date, p.gross_amount, p.deduction_amount,
                          p.net_amount, p.raw_invoice_ref, p.raw_code, m.decision, m.method, m.confidence, m.explanation
                   FROM live.match m JOIN live.payment p USING (payment_line_id)
                   WHERE m.match_run_id = %s
                   ORDER BY m.decision <> 'auto', m.confidence DESC, p.payment_line_id""", (run[0],)):
            payments.append({"payment_line_id": r[0], "source": r[1], "sample_key": r[2], "payment_date": _iso(r[3]),
                             "gross": str(r[4]), "deduction": str(r[5]), "net": str(r[6]), "reference": r[7],
                             "code": r[8], "decision": r[9], "method": r[10], "confidence": float(r[11]),
                             "explanation": r[12]})
    added = [{"payment_line_id": r[0], "payment_date": _iso(r[1]), "gross": str(r[2]), "deduction": str(r[3]),
              "net": str(r[4]), "reference": r[5], "code": r[6]}
             for r in conn.execute("""SELECT payment_line_id, payment_date, gross_amount, deduction_amount, net_amount,
                                             raw_invoice_ref, raw_code FROM live.payment
                                      WHERE upload_id = %s ORDER BY payment_line_id""", (upload_id,))]
    return {
        "upload_id": u[0], "sample_key": u[1], "created_at": u[12].isoformat(), "expires_at": u[13].isoformat(),
        "image": {"mime_type": u[2], "bytes": u[3], "width": u[4], "height": u[5]},
        "layout": {"known": u[6] is not None, "key": u[6], "distance": u[7], "layout_model_id": u[8]},
        "read": {"extractor_version": u[10], "rules_model_id": u[9], "seconds": u[11], "flow": FLOW_VERSION},
        "fields": list(fields.values()),
        "match": None if run is None else {"status": run[1], "engine_version": run[2], "invoice": run[3],
                                           "created_at": run[4].isoformat(), "runs": runs, "payments": payments},
        "added_payments": added,
    }


def sample_payments(conn: psycopg.Connection) -> list[dict]:
    return [{"sample_key": r[0], "payment_date": _iso(r[1]), "gross": str(r[2]), "deduction": str(r[3]),
             "net": str(r[4]), "reference": r[5], "code": r[6]}
            for r in conn.execute("""SELECT sample_key, payment_date, gross_amount, deduction_amount, net_amount,
                                            raw_invoice_ref, raw_code FROM live.payment WHERE source = 'sample'
                                     ORDER BY sample_key""")]


def seed_samples(conn: psycopg.Connection, data: dict | None = None) -> int:
    """Insert or refresh the published sample payments. Run as the database owner (make live-seed)."""
    data = data or samples()
    n = 0
    for s in data["samples"]:
        p = s.get("payment")
        if not p:
            continue
        gross, ded = Decimal(p["gross"]), Decimal(p.get("deduction", "0"))
        conn.execute(
            """INSERT INTO live.payment (source, sample_key, payment_date, gross_amount, deduction_amount, net_amount,
                                         raw_invoice_ref, raw_code)
               VALUES ('sample', %s, %s, %s, %s, %s, %s, %s)
               ON CONFLICT (sample_key) DO UPDATE SET payment_date = EXCLUDED.payment_date,
                   gross_amount = EXCLUDED.gross_amount, deduction_amount = EXCLUDED.deduction_amount,
                   net_amount = EXCLUDED.net_amount, raw_invoice_ref = EXCLUDED.raw_invoice_ref,
                   raw_code = EXCLUDED.raw_code""",
            (s["key"], p["date"], gross, ded, gross - ded, p.get("reference"), p.get("code")))
        n += 1
    return n
