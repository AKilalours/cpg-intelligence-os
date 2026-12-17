"""The public, write-enabled API for the live upload-to-match flow (docs/decisions.md 145).

A separate app from cpgos.api.app on purpose: the main API stays read-only in public, and this one exposes
only what the flow needs. Run it with: make live-api (locally) or deploy/live/Dockerfile (hosted).

Guards, outermost first:
- a body cap on every request (413 before the body is read when Content-Length says so, and while reading
  when it does not);
- rate limits per client address and for the whole server (429 with Retry-After);
- one page read at a time, with a time limit, so one visitor cannot hold the only worker (503 with Retry-After);
- the image check in cpgos.live (type by the bytes, pixel cap before decoding);
- every statement runs as the cpgos_live role, which can write live.* only.

A result is opened by its id plus the key returned once at upload, sent in the X-Result-Token header and never
in the address, so keys do not end up in access logs or browser history.
"""

from __future__ import annotations

import asyncio
import os
import subprocess
import threading
import time
from collections import deque
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import date

import psycopg
from fastapi import FastAPI, Header, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from cpgos import config, live
from cpgos.documents import ocr
from cpgos.finance import cashapp

DEFAULT_ORIGINS = "https://akilalours.github.io,http://localhost:3100"
BODY_LIMIT = live.MAX_BYTES + 64_000
READ_TIMEOUT = float(os.environ.get("CPGOS_LIVE_READ_TIMEOUT", "90"))      # seconds for one page's OCR
QUEUE_WAIT = 30.0                                                           # seconds a request waits for the reader

app = FastAPI(title="CPG Intelligence OS live API", version=live.FLOW_VERSION, docs_url=None, redoc_url=None,
              openapi_url=None)


class BodyLimit:
    """Pure ASGI: refuse a body over the limit, whether or not the client said how long it is. A body with no
    Content-Length is read here, up to the limit, before the app sees it: an error raised mid-read inside the
    app would be turned into a 400 by the JSON parser instead of a 413."""

    def __init__(self, app, limit: int):
        self.app, self.limit = app, limit

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        length = dict(scope.get("headers") or []).get(b"content-length")
        if length is not None:
            if not length.isdigit() or int(length) > self.limit:
                return await too_large(send)
            return await self.app(scope, receive, send)
        body, more = bytearray(), True
        while more:
            msg = await receive()
            if msg["type"] != "http.request":
                return
            body += msg.get("body", b"")
            more = msg.get("more_body", False)
            if len(body) > self.limit:
                return await too_large(send)
        sent = False

        async def replay():
            nonlocal sent
            if not sent:
                sent = True
                return {"type": "http.request", "body": bytes(body), "more_body": False}
            return await receive()

        await self.app(scope, replay, send)


async def too_large(send):
    body = b'{"error":"too_large","message":"The request is too large."}'
    await send({"type": "http.response.start", "status": 413,
                "headers": [(b"content-type", b"application/json"), (b"content-length", str(len(body)).encode())]})
    await send({"type": "http.response.body", "body": body})


app.add_middleware(
    CORSMiddleware,
    allow_origins=[o.strip() for o in (config.get("CPGOS_LIVE_ORIGINS") or DEFAULT_ORIGINS).split(",") if o.strip()],
    allow_methods=["GET", "POST"],
    allow_headers=["Content-Type", "X-Result-Token"],
    allow_credentials=False,
    max_age=600,
)
app.add_middleware(BodyLimit, limit=BODY_LIMIT)


# ---------------------------------------------------------------- rate limits

class Limiter:
    """Sliding-window counts in memory. The free host runs one instance, so memory is the whole picture;
    a restart forgets the counts, which only ever errs toward letting a visitor in."""

    def __init__(self):
        self.hits: dict[tuple[str, str], deque] = {}
        self.lock = threading.Lock()

    def take(self, bucket: str, key: str, limit: int, window: float, now: float | None = None) -> float:
        """0 if allowed (and counted); otherwise seconds until the oldest hit leaves the window."""
        now = time.monotonic() if now is None else now
        with self.lock:
            q = self.hits.setdefault((bucket, key), deque())
            while q and q[0] <= now - window:
                q.popleft()
            if len(q) >= limit:
                return q[0] + window - now
            q.append(now)
            if len(self.hits) > 50_000:                       # forget idle addresses
                for k in [k for k, v in self.hits.items() if not v or v[-1] <= now - 3600]:
                    del self.hits[k]
            return 0.0


LIMITS = {                    # bucket: (per address, per window seconds, whole server)
    "upload": (6, 600, 120),
    "write": (30, 600, 600),
    "read": (240, 600, 6000),
}
limiter = Limiter()


def client_address(request: Request) -> str:
    """The address the host's proxy saw. Hosts append the connecting address to X-Forwarded-For, so count
    CPGOS_LIVE_PROXY_HOPS entries from the right; anything further left was written by the client."""
    hops = int(os.environ.get("CPGOS_LIVE_PROXY_HOPS", "1"))
    xff = [p.strip() for p in request.headers.get("x-forwarded-for", "").split(",") if p.strip()]
    if hops > 0 and len(xff) >= hops:
        return xff[-hops]
    return request.client.host if request.client else "unknown"


def limit(request: Request, bucket: str) -> None:
    per, window, total = LIMITS[bucket]
    wait = max(limiter.take(bucket, client_address(request), per, window),
               limiter.take(bucket + ":all", "*", total, window))
    if wait:
        raise live.Rejected("rate", "Too many requests. Try again in a few minutes.", 429) from RetryAfter(wait)


class RetryAfter(Exception):
    def __init__(self, seconds: float):
        self.seconds = max(1, int(seconds + 0.999))


@app.exception_handler(live.Rejected)
async def rejected(_: Request, e: live.Rejected):
    headers = {}
    if isinstance(e.__cause__, RetryAfter):
        headers["Retry-After"] = str(e.__cause__.seconds)
    return JSONResponse({"error": e.code, "message": e.message}, status_code=e.status, headers=headers)


@app.exception_handler(psycopg.OperationalError)
async def db_down(_: Request, e: psycopg.OperationalError):
    return JSONResponse({"error": "database", "message": "The database is waking up. Try again in a moment."},
                        status_code=503, headers={"Retry-After": "5"})


@app.exception_handler(LookupError)
async def not_set_up(_: Request, e: LookupError):
    return JSONResponse({"error": "not_ready", "message": "The reader is not set up on this server yet."},
                        status_code=503)


# ---------------------------------------------------------------- database

def database_url() -> str:
    url = config.get("CPGOS_DATABASE_URL")
    if not url:
        raise RuntimeError("CPGOS_DATABASE_URL is not set")
    return url


@contextmanager
def tx(read_only: bool = False) -> Iterator[psycopg.Connection]:
    """One transaction as the live role. A new connection per request: the free database sleeps when idle,
    and a pool would hold connections that keep it awake."""
    with psycopg.connect(database_url(), connect_timeout=15) as conn:
        with conn.transaction():
            if read_only:
                conn.execute("SET TRANSACTION READ ONLY")
            live.as_live(conn)
            yield conn


def not_found() -> live.Rejected:
    return live.Rejected("not_found", "No saved result with that id and key. Results are kept for 7 days.", 404)


def _open(conn, upload_id: int, token: str | None) -> None:
    if not live.opens(conn, upload_id, token):
        raise not_found()


# ---------------------------------------------------------------- reading, one page at a time

reader = asyncio.Semaphore(1)


async def read_page(checked: live.CheckedImage, models):
    rid, model, lid, router = models
    try:
        await asyncio.wait_for(reader.acquire(), QUEUE_WAIT)
    except asyncio.TimeoutError:
        raise live.Rejected("busy", "Another invoice is being read. Try again in a minute.", 503) \
            from RetryAfter(30)
    try:
        return await run_in_threadpool(live.read_invoice, checked.image, model, router, READ_TIMEOUT)
    except subprocess.TimeoutExpired:
        raise live.Rejected("timeout", "Reading this page took too long. Try a smaller or clearer image.",
                            422) from None
    finally:
        reader.release()


# ---------------------------------------------------------------- routes

@app.get("/live/health")
def health() -> dict:
    """Liveness only. It does not touch the database, so the host's health checks never wake it."""
    return {"ok": True, "flow": live.FLOW_VERSION}


@app.get("/live/status")
def status(request: Request) -> dict:
    limit(request, "read")
    with tx(read_only=True) as conn:
        rid, _, lid, _ = live.load_models(conn)
        uploads = conn.execute("SELECT count(*) FROM live.upload").fetchone()[0]
    engine = ocr.engine_id()
    return {"flow": live.FLOW_VERSION, "engine_version": cashapp.ENGINE_VERSION, "ocr": engine,
            "ocr_expected": live.OCR_SERIES, "ocr_problem": live.ocr_problem(engine),
            "commit": os.environ.get("RENDER_GIT_COMMIT"),   # set by Render for the commit it built
            "rules_model_id": rid, "layout_model_id": lid, "saved_results": uploads,
            "limits": {"max_bytes": live.MAX_BYTES, "uploads_per_10_min": LIMITS["upload"][0],
                       "kept_days": 7}}


@app.get("/live/samples")
def samples(request: Request) -> dict:
    """The published sample invoices and the simulated remittance they are matched against."""
    limit(request, "read")
    data = live.samples()
    with tx(read_only=True) as conn:
        payments = live.sample_payments(conn)
    keys = ("key", "document_id", "image", "scenario", "title")
    return {"samples": [{k: s[k] for k in keys} for s in data["samples"]],
            "payments": payments}


@app.post("/live/invoices", status_code=201)
async def upload(request: Request) -> JSONResponse:
    """The body is the image itself (Content-Type image/png or image/jpeg). Reads it, saves what was read,
    matches it, and returns the saved result with the key that opens it again."""
    limit(request, "upload")
    data = bytearray()
    async for chunk in request.stream():
        data += chunk
        if len(data) > live.MAX_BYTES:
            raise live.Rejected("too_large", f"The file is larger than {live.MAX_BYTES // 1_000_000} MB.", 413)
    checked = live.check_image(bytes(data))
    sample_key = {s["image_sha256"]: s["key"] for s in live.samples()["samples"]}.get(checked.sha256)
    with tx(read_only=True) as conn:
        models = live.load_models(conn)
    reading = await read_page(checked, models)

    def save():
        with tx() as conn:
            live.purge(conn)
            uid, token = live.save_upload(conn, checked, reading, (models[0], models[2]), sample_key)
            live.run_match(conn, uid)
            return uid, token, live.result(conn, uid)

    uid, token, res = await run_in_threadpool(save)
    return JSONResponse({**res, "token": token}, status_code=201)


@app.get("/live/invoices/{upload_id}")
def get_result(upload_id: int, request: Request, x_result_token: str | None = Header(None)) -> dict:
    limit(request, "read")
    with tx(read_only=True) as conn:
        _open(conn, upload_id, x_result_token)
        return live.result(conn, upload_id)


class PaymentIn(BaseModel):
    amount: str = Field(max_length=20)
    reference: str | None = Field(None, max_length=60)
    payment_date: date
    deduction: str | None = Field(None, max_length=20)
    code: str | None = Field(None, max_length=60)


@app.post("/live/invoices/{upload_id}/payments")
def add_payment(upload_id: int, body: PaymentIn, request: Request,
                x_result_token: str | None = Header(None)) -> dict:
    """Add a payment line this invoice should be matched against, then match again."""
    limit(request, "write")
    with tx() as conn:
        _open(conn, upload_id, x_result_token)
        live.add_payment(conn, upload_id, body.amount, body.reference, body.payment_date, body.deduction or 0,
                         body.code)
        live.run_match(conn, upload_id)
        return live.result(conn, upload_id)


class CorrectionIn(BaseModel):
    field: str = Field(max_length=40)
    value: str = Field(max_length=120)


@app.post("/live/invoices/{upload_id}/corrections")
def correct(upload_id: int, body: CorrectionIn, request: Request,
            x_result_token: str | None = Header(None)) -> dict:
    """Type a value the read missed or got wrong, then match again. The read value is kept beside it."""
    limit(request, "write")
    with tx() as conn:
        _open(conn, upload_id, x_result_token)
        live.correct_field(conn, upload_id, body.field, body.value)
        live.run_match(conn, upload_id)
        return live.result(conn, upload_id)
