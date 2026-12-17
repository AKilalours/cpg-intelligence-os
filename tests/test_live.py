"""The live upload-to-match flow (docs/decisions.md 145): image checks, the real read on a rendered invoice,
each sample scenario through the real engine, role isolation, and the public endpoint's guards."""

from __future__ import annotations

import importlib.util
import io
import json
import shutil
import uuid
from datetime import date
from decimal import Decimal
from pathlib import Path

import psycopg
import pytest
from psycopg.conninfo import make_conninfo
from fastapi.testclient import TestClient
from PIL import Image, ImageDraw, ImageFont

from cpgos import live
from cpgos.db import MIGRATIONS_DIR
from cpgos.documents import rules

from .conftest import ADMIN_URL, _url_for

ROOT = Path(__file__).resolve().parents[1]
needs_ocr = pytest.mark.skipif(shutil.which("tesseract") is None, reason="tesseract not installed")

LEXICON = {"invoice_number": [("Invoice Number", 3)], "invoice_date": [("Invoice Date", 3)],
           "total": [("Total", 3)], "subtotal": [("Subtotal", 3)], "currency": [("Currency", 3)]}


def page(lines: list[str], fmt: str = "PNG", size=(1240, 1754)) -> bytes:
    """An invoice page drawn with Pillow's bundled font, so the test reads the same on every machine."""
    im = Image.new("RGB", size, "white")
    d = ImageDraw.Draw(im)
    f = ImageFont.load_default(size=28)
    for i, t in enumerate(lines):
        d.text((100, 120 + i * 70), t, fill="black", font=f)
    buf = io.BytesIO()
    im.save(buf, fmt)
    return buf.getvalue()


INVOICE = ["Northwind Supply Co", "INVOICE", "Invoice Number: INV55501234", "Invoice Date: 2021-03-04",
           "Bill to: Riverside Market", "Subtotal: 1200.00", "Total: 1250.00", "Currency: USD"]


def seed_model(conn) -> int:
    return rules.save_model(conn, rules.RulesModel({}, LEXICON, trained_on={"test": True}))


# ---------------------------------------------------------------- image checks

def test_accepts_png_and_jpeg_by_their_bytes():
    assert live.check_image(page(["x"])).mime_type == "image/png"
    assert live.check_image(page(["x"], "JPEG")).mime_type == "image/jpeg"


@pytest.mark.parametrize("data,code", [
    (b"", "empty"),
    (b"%PDF-1.7 not an image", "type"),
    (b"GIF89a" + b"\0" * 100, "type"),
    (b"\x89PNG\r\n\x1a\n" + b"\0" * 100, "unreadable"),
])
def test_refuses_what_is_not_a_png_or_jpeg(data, code):
    with pytest.raises(live.Rejected) as e:
        live.check_image(data)
    assert e.value.code == code


def test_a_png_header_on_a_jpeg_body_is_refused():
    jpeg = page(["x"], "JPEG")
    with pytest.raises(live.Rejected) as e:
        live.check_image(b"\x89PNG\r\n\x1a\n" + jpeg)
    assert e.value.code in ("unreadable", "type")


def test_a_small_file_that_decodes_to_huge_pixels_is_refused_before_decoding():
    # A 10000 x 10000 white PNG compresses to a few hundred KB but would need 100 MB of memory to decode.
    buf = io.BytesIO()
    Image.new("1", (10_000, 10_000), 1).save(buf, "PNG")
    assert len(buf.getvalue()) < live.MAX_BYTES
    with pytest.raises(live.Rejected) as e:
        live.check_image(buf.getvalue())
    assert e.value.code == "too_many_pixels" and e.value.status == 413


def test_too_large_and_too_small():
    with pytest.raises(live.Rejected) as e:
        live.check_image(b"\x89PNG\r\n\x1a\n" + b"\0" * live.MAX_BYTES)
    assert e.value.code == "too_large"
    with pytest.raises(live.Rejected) as e:
        live.check_image(page(["x"], size=(200, 200)))
    assert e.value.code == "too_small"


# ---------------------------------------------------------------- reading and matching, no database

@needs_ocr
def test_reads_a_rendered_invoice_with_the_real_tier_one():
    checked = live.check_image(page(INVOICE))
    reading = live.read_invoice(checked.image, rules.RulesModel({}, LEXICON), None, timeout=60)
    got = {e.field_name: e.value for e in reading.extractions}
    assert got["invoice_number"] == "INV55501234"
    assert got["invoice_date"] == "2021-03-04"
    assert got["total"] == "1250.00"
    assert reading.layout_key is None


def sample_lines(data: dict) -> list[tuple]:
    out = []
    for i, s in enumerate(data["samples"], start=1):
        p = s["payment"]
        if p:
            gross, ded = Decimal(p["gross"]), Decimal(p.get("deduction", "0"))
            out.append((i, date.fromisoformat(p["date"]), gross - ded, p.get("reference"), live.PARTNER, gross, ded,
                        p.get("code")))
    return out


EXPECTED = {   # what the engine must decide when the read equals the accepted values
    "exact": ("matched", "auto", 0.99),
    "typo": ("matched", "auto", 0.95),
    "no_reference": ("review", "review", 0.85),
    "deduction": ("matched", "auto", 0.98),
    "short_pay": ("review", "review", 0.80),
    "no_payment": ("unmatched", None, None),
}


@pytest.mark.parametrize("scenario", list(EXPECTED))
def test_each_sample_shows_its_branch_of_the_engine(scenario):
    data = live.samples()
    s = next(x for x in data["samples"] if x["scenario"] == scenario)
    inv = live.invoice_values(dict(s["accepted"]), {})
    status, ms = live.match_invoice(inv, sample_lines(data))
    want_status, want_decision, want_conf = EXPECTED[scenario]
    assert status == want_status
    if want_decision is None:
        assert ms == []
    else:
        assert len(ms) == 1, "only this sample's own payment may match it"
        assert ms[0].decision == want_decision and ms[0].confidence == want_conf


def test_missing_fields_stop_before_the_engine():
    # The engine compares invoice numbers and dates; a missing one would crash it (within_one_edit on None),
    # so the flow asks a person for the value instead.
    inv = live.invoice_values({"invoice_number": "INV1", "invoice_date": None, "total": "10.00"}, {})
    assert inv["missing"] == ["invoice_date"]
    assert live.match_invoice(inv, [(1, date(2020, 1, 1), Decimal("10"), None, 1, Decimal("10"), 0, None)]) \
        == ("needs_fields", [])


def test_a_typed_value_wins_and_amount_due_stands_in_for_a_missing_total():
    inv = live.invoice_values({"invoice_number": "INV1", "invoice_date": "2020-01-01", "amount_due": "9.00"},
                              {"invoice_number": "INV2"})
    assert inv["invoice_number"] == "INV2" and inv["total"] == "9.00" and inv["total_from"] == "amount_due"
    assert inv["missing"] == []


def live_script():
    spec = importlib.util.spec_from_file_location("live_script", ROOT / "scripts" / "live.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_samples_file_is_reproducible_from_the_snapshot():
    mod = live_script()
    assert mod.render(mod.build_samples()) == live.SAMPLES_PATH.read_text()
    for s in live.samples()["samples"]:
        assert (ROOT / "public-snapshot" / s["image"]).is_file()


# ---------------------------------------------------------------- the database

def test_the_live_role_cannot_touch_anything_outside_live(conn):
    with conn.transaction():
        live.as_live(conn)
        conn.execute("SELECT count(*) FROM rules_model").fetchone()
    for sql in ["SELECT count(*) FROM invoice", "INSERT INTO trading_partner (name) VALUES ('x')",
                "SELECT count(*) FROM remittance_line", "DELETE FROM rules_model"]:
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            with conn.transaction():
                live.as_live(conn)
                conn.execute(sql)


def test_migration_works_for_a_database_owner_that_is_not_a_superuser():
    """Hosted Postgres gives you an owner with CREATEROLE but not superuser. Since Postgres 16 creating a role
    no longer lets its creator switch to it, so SET ROLE cpgos_live failed there. Reproduce that, then run the
    migration's own role block (with a fresh role name, since roles are shared across the test server)."""
    who, role, dbname = (f"owner_{uuid.uuid4().hex[:8]}", f"live_{uuid.uuid4().hex[:8]}",
                         f"cpgos_owner_{uuid.uuid4().hex[:8]}")
    with psycopg.connect(ADMIN_URL, autocommit=True) as admin:
        admin.execute(f"CREATE ROLE {who} LOGIN CREATEROLE PASSWORD 'pw'")
        admin.execute(f'CREATE DATABASE "{dbname}" OWNER {who}')
    url = make_conninfo(_url_for(dbname), user=who, password="pw")
    try:
        with psycopg.connect(url, autocommit=True) as c:
            c.execute(f"CREATE ROLE {role} NOLOGIN")
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                c.execute(f"SET ROLE {role}")
            sql = (MIGRATIONS_DIR / "0027_live_upload_flow.sql").read_text()
            block = sql[sql.index("DO $$"):sql.index("$$;") + 3].replace("cpgos_live", role)
            c.execute(block)
            c.execute(f"SET ROLE {role}")
            assert c.execute("SELECT current_user").fetchone()[0] == role
            c.execute("RESET ROLE")
    finally:
        with psycopg.connect(ADMIN_URL, autocommit=True) as admin:
            admin.execute(f'DROP DATABASE IF EXISTS "{dbname}" WITH (FORCE)')
            admin.execute(f"DROP ROLE IF EXISTS {role}")
            admin.execute(f"DROP ROLE IF EXISTS {who}")


def fake_reading(values: dict) -> live.Reading:
    ex = [rules.Extraction(f, v, v or "", [0.1, 0.1, 0.2, 0.2] if v else None, "label_search", {})
          for f, v in values.items()]
    return live.Reading(ex, None, None, 0.5)


def store(conn, values: dict, sample_key=None) -> tuple[int, str]:
    with conn.transaction():
        live.seed_samples(conn)
        rid = seed_model(conn)
    checked = live.check_image(page(["x"]))
    with conn.transaction():
        live.as_live(conn)
        uid, token = live.save_upload(conn, checked, fake_reading(values), (rid, None), sample_key)
        live.run_match(conn, uid)
    return uid, token


def test_save_match_correct_and_add_a_payment(conn):
    acc = next(s for s in live.samples()["samples"] if s["scenario"] == "exact")["accepted"]
    uid, token = store(conn, {**acc, "invoice_date": None})
    with conn.transaction():
        live.as_live(conn)
        assert live.opens(conn, uid, token) and not live.opens(conn, uid, token + "x")
        assert not live.opens(conn, uid, None) and not live.opens(conn, uid + 1, token)
        res = live.result(conn, uid)
    assert res["match"]["status"] == "needs_fields" and res["match"]["invoice"]["missing"] == ["invoice_date"]

    with conn.transaction():
        live.as_live(conn)
        assert live.correct_field(conn, uid, "invoice_date", "April 24, 2002") == "2002-04-24"
        live.run_match(conn, uid)
        res = live.result(conn, uid)
    m = res["match"]
    assert m["status"] == "matched" and m["runs"] == 2
    assert [(p["source"], p["decision"], p["confidence"]) for p in m["payments"]] == [("sample", "auto", 0.99)]
    date_row = next(f for f in res["fields"] if f["field"] == "invoice_date")
    assert date_row["source"] == "person" and date_row["read"] is None

    # A second, unexplained short payment the visitor expects: the engine sends it to a person.
    with conn.transaction():
        live.as_live(conn)
        live.add_payment(conn, uid, "100.00", acc["invoice_number"], date(2002, 6, 1))
        live.run_match(conn, uid)
        res = live.result(conn, uid)
    assert len(res["added_payments"]) == 1
    assert {p["source"] for p in res["match"]["payments"]} == {"sample", "visitor"}


def test_a_visitors_payment_is_never_seen_by_another_upload(conn):
    acc = {"invoice_number": "INV900", "invoice_date": "2020-01-01", "total": "77.00"}
    a, _ = store(conn, acc)
    b, _ = store(conn, acc)
    with conn.transaction():
        live.as_live(conn)
        live.add_payment(conn, a, "77.00", "INV900", date(2020, 1, 20))
        assert live.run_match(conn, a) == "matched"
        assert live.run_match(conn, b) == "unmatched"


@pytest.mark.parametrize("args,code", [
    (("0", None), "amount"), (("-5", None), "amount"), (("1.234", None), "amount"), (("abc", None), "amount"),
    (("1e9", None), "amount"), (("10", "x" * 50), "reference"), (("10", "INV1; DROP"), "reference"),
])
def test_payment_input_is_checked(conn, args, code):
    uid, _ = store(conn, {"invoice_number": "INV1", "invoice_date": "2020-01-01", "total": "10.00"})
    with pytest.raises(live.Rejected) as e:
        with conn.transaction():
            live.as_live(conn)
            live.add_payment(conn, uid, args[0], args[1], date(2020, 2, 1))
    assert e.value.code == code


def test_only_the_invoice_fields_can_be_typed(conn):
    uid, _ = store(conn, {"invoice_number": "INV1", "invoice_date": "2020-01-01", "total": "10.00"})
    for field, value, code in [("buyer_name", "x", "field"), ("total", "ten", "value"), ("total", "", "value")]:
        with pytest.raises(live.Rejected) as e:
            with conn.transaction():
                live.as_live(conn)
                live.correct_field(conn, uid, field, value)
        assert e.value.code == code


def test_expired_and_overflow_uploads_are_deleted(conn, monkeypatch):
    uid, token = store(conn, {"invoice_number": "INV1", "invoice_date": "2020-01-01", "total": "10.00"})
    conn.execute("UPDATE live.upload SET expires_at = now() - interval '1 second' WHERE upload_id = %s", (uid,))
    with conn.transaction():
        live.as_live(conn)
        assert not live.opens(conn, uid, token)
        assert live.purge(conn) == 1
    monkeypatch.setattr(live, "KEEP_UPLOADS", 2)
    ids = [store(conn, {"invoice_number": "INV1"})[0] for _ in range(4)]
    with conn.transaction():
        live.as_live(conn)
        live.purge(conn)
        left = [r[0] for r in conn.execute("SELECT upload_id FROM live.upload ORDER BY upload_id")]
    assert left == ids[-2:]
    assert conn.execute("SELECT count(*) FROM live.payment WHERE source = 'sample'").fetchone()[0] == 5


# ---------------------------------------------------------------- the endpoint

@pytest.fixture
def api(db_url, monkeypatch):
    from cpgos.api import live as live_api
    monkeypatch.setenv("CPGOS_DATABASE_URL", db_url)
    monkeypatch.setattr(live_api, "limiter", live_api.Limiter())
    with psycopg.connect(db_url, autocommit=True) as c, c.transaction():
        seed_model(c)
        live.seed_samples(c)
    live._models.clear()
    return TestClient(live_api.app), live_api


@needs_ocr
def test_upload_read_match_save_and_show_through_the_api(api):
    client, _ = api
    r = client.post("/live/invoices", content=page(INVOICE), headers={"Content-Type": "image/png"})
    assert r.status_code == 201, r.text
    res = r.json()
    token, uid = res.pop("token"), res["upload_id"]
    values = {f["field"]: f["value"] for f in res["fields"]}
    assert (values["invoice_number"], values["invoice_date"], values["total"]) == ("INV55501234", "2021-03-04",
                                                                                   "1250.00")
    assert res["match"]["status"] == "unmatched"

    assert client.get(f"/live/invoices/{uid}").status_code == 404
    assert client.get(f"/live/invoices/{uid}", headers={"X-Result-Token": "nope"}).status_code == 404
    h = {"X-Result-Token": token}
    assert client.get(f"/live/invoices/{uid}", headers=h).json() == res

    r = client.post(f"/live/invoices/{uid}/payments", headers=h,
                    json={"amount": "1250.00", "reference": "INV55501243", "payment_date": "2021-04-01"})
    assert r.status_code == 200, r.text
    top = r.json()["match"]["payments"][0]
    assert (r.json()["match"]["status"], top["decision"], top["confidence"]) == ("matched", "auto", 0.95)
    assert client.post(f"/live/invoices/{uid}/payments", json={"amount": "1", "payment_date": "2021-04-01"}
                       ).status_code == 404


def test_the_api_refuses_bad_uploads_without_reading_them(api):
    client, _ = api
    assert client.post("/live/invoices", content=b"%PDF-1.7", headers={"Content-Type": "application/pdf"}
                       ).status_code == 415
    r = client.post("/live/invoices", content=b"\0" * (live.MAX_BYTES + 100_000),
                    headers={"Content-Type": "image/png"})
    assert r.status_code == 413


def test_the_body_cap_holds_without_a_content_length(api):
    client, _ = api

    def chunks():
        for _ in range(64):
            yield b"\0" * 100_000

    r = client.post("/live/invoices/1/corrections", content=chunks(), headers={"Content-Type": "application/json"})
    assert r.status_code == 413


def test_uploads_are_rate_limited_per_address(api):
    client, live_api = api
    per = live_api.LIMITS["upload"][0]
    codes = [client.post("/live/invoices", content=b"x", headers={"X-Forwarded-For": "203.0.113.9"}).status_code
             for _ in range(per + 1)]
    assert codes[:per] == [415] * per and codes[per] == 429
    # Another address still gets in, and a spoofed left-hand entry does not reset the count.
    assert client.post("/live/invoices", content=b"x", headers={"X-Forwarded-For": "203.0.113.10"}
                       ).status_code == 415
    r = client.post("/live/invoices", content=b"x", headers={"X-Forwarded-For": "1.2.3.4, 203.0.113.9"})
    assert r.status_code == 429 and int(r.headers["Retry-After"]) > 0


def test_health_does_not_need_the_database(monkeypatch):
    from cpgos.api import live as live_api
    monkeypatch.setenv("CPGOS_DATABASE_URL", "postgresql://nobody@127.0.0.1:1/none")
    assert TestClient(live_api.app).get("/live/health").json()["ok"] is True


def test_cors_allows_only_the_configured_site(api):
    client, _ = api
    ok = client.options("/live/invoices", headers={"Origin": "https://akilalours.github.io",
                                                   "Access-Control-Request-Method": "POST",
                                                   "Access-Control-Request-Headers": "content-type"})
    assert ok.headers.get("access-control-allow-origin") == "https://akilalours.github.io"
    bad = client.options("/live/invoices", headers={"Origin": "https://example.com",
                                                    "Access-Control-Request-Method": "POST"})
    assert "access-control-allow-origin" not in bad.headers


def test_the_main_api_still_has_no_live_routes():
    from cpgos.api import app as main
    assert not [r.path for r in main.app.routes if getattr(r, "path", "").startswith("/live")]


def test_samples_json_lists_what_the_page_needs():
    data = json.loads(live.SAMPLES_PATH.read_text())
    assert {s["scenario"] for s in data["samples"]} == set(EXPECTED)


# ---------------------------------------------------------------- the OCR the numbers were measured with
# The first live server ran Debian bookworm's Tesseract 5.3.0 while every number and sample answer came from
# 5.5. One sample's invoice number was not read, and make live-check still exited 0. These tests fail on that.

DEBIAN_TESSERACT = {"bookworm": "5.3", "trixie": "5.5"}     # Tesseract series each Debian release ships


@pytest.mark.parametrize("version,series", [("5.5.4", "5.5"), ("v5.5.0", "5.5"), ("tesseract-5.3.0-psm3-x2", "5.3")])
def test_ocr_series_is_read_from_a_version_or_an_engine_id(version, series):
    assert live.ocr_series(version) == series


def test_only_the_measured_ocr_series_passes():
    assert live.ocr_problem("tesseract-5.5.4-psm3-x2") is None
    assert "5.3" in live.ocr_problem("tesseract-5.3.0-psm3-x2")


def test_the_server_image_installs_the_measured_ocr_and_refuses_any_other():
    text = (ROOT / "deploy" / "live" / "Dockerfile").read_text()
    base = next(line for line in text.splitlines() if line.startswith("FROM "))
    release = base.rsplit("-", 1)[-1]
    assert DEBIAN_TESSERACT.get(release) == live.OCR_SERIES, f"{base} ships Tesseract {DEBIAN_TESSERACT.get(release)}"
    assert "live.ocr_problem(" in text and "sys.exit(" in text      # the build stops on another series


class FakeServer:
    """Answers like the live API: a status line, then one read per uploaded sample."""

    def __init__(self, engine: str, misread: str | None = None):
        self.engine, self.misread = engine, misread
        self.samples = {s["image_sha256"]: s for s in live.samples()["samples"]}

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def get(self, url):
        return Reply(200, {"ocr": self.engine})

    def post(self, url, content, headers):
        import hashlib
        s = self.samples[hashlib.sha256(content).hexdigest()]
        values = dict(s["accepted"])
        if s["key"] == self.misread:
            values["invoice_number"] = None
        return Reply(201, {"fields": [{"field": k, "value": v} for k, v in values.items()],
                           "read": {"seconds": 0.1}, "layout": {"known": False},
                           "match": {"status": "matched", "payments": []}})


class Reply:
    def __init__(self, status_code, body):
        self.status_code, self.body, self.text = status_code, body, json.dumps(body)

    def json(self):
        return self.body


@pytest.mark.parametrize("engine,misread,code", [
    ("tesseract-5.5.4-psm3-x2", None, 0),
    ("tesseract-5.3.0-psm3-x2", None, 1),             # the wrong OCR alone fails the check
    ("tesseract-5.5.4-psm3-x2", "sample-9707", 1),     # a sample read differently fails it too
])
def test_live_check_fails_on_the_wrong_ocr_or_a_different_read(monkeypatch, capsys, engine, misread, code):
    import httpx
    mod = live_script()
    monkeypatch.setattr(httpx, "Client", lambda **kw: FakeServer(engine, misread))
    assert mod.cmd_check(type("Args", (), {"api": "http://server"})()) == code
    assert capsys.readouterr().out.strip().splitlines()[-1].startswith("DONE" if code == 0 else "STOP")


# ---------------------------------------------------------------- is the deployed server the measured one?

STALE = {"flow": "live-1.0.0", "engine_version": "cashapp-1.1.0", "ocr": "tesseract-5.3.0-psm3-x2",
         "rules_model_id": 1, "layout_model_id": 1, "saved_results": 15}   # what the live server said on 2026-12-17


def test_the_stale_live_server_fails_the_status_check():
    problems = live.live_problems(STALE)
    assert any("Tesseract 5.3" in p for p in problems)
    assert any("before the OCR check" in p for p in problems)
    assert any("commit" in p for p in problems)


def test_a_redeployed_server_on_the_measured_tesseract_passes():
    ok = STALE | {"ocr": "tesseract-5.5.0-psm3-x2", "ocr_expected": "5.5", "ocr_problem": None, "commit": "abc123"}
    assert live.live_problems(ok) == []
    assert live.live_problems(ok | {"ocr": "tesseract-5.3.0-psm3-x2"})            # right code, wrong OCR still fails
    assert live.live_problems({"detail": "Not Found"})                             # not the live API at all


def test_status_reports_the_commit_render_built(api, monkeypatch):
    client, live_api = api
    monkeypatch.setattr(live_api.ocr, "engine_id", lambda: "tesseract-5.5.0-psm3-x2")
    monkeypatch.setenv("RENDER_GIT_COMMIT", "f837053")
    s = client.get("/live/status").json()
    assert s["commit"] == "f837053" and live.live_problems(s) == []
