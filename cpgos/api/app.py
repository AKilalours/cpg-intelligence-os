"""HTTP API over the canonical data model.

Read endpoints run inside a READ ONLY transaction, so even a bug in a query
cannot modify the ledger. The only write endpoints are human reviews; they
run as the database's reviewer role, which can record reviews, remembered
corrections, and audit events, and nothing else. Every number returned is
computed from database rows at request time; nothing is hardcoded.
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from datetime import date

import psycopg
import yaml
from fastapi import Depends, FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from psycopg.rows import dict_row

from cpgos import config
from cpgos.api import schemas as s
from cpgos.datasets.registry import ACCEPT_PATH, load_registry
from cpgos.finance import deductions as ded
from cpgos.finance.cashapp import CASH_LINE_SQL

app = FastAPI(title="CPG Intelligence OS API", version="0.1.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=(config.get("CPGOS_CORS_ORIGINS")
                   or f"http://localhost:{config.get('CPGOS_WEB_PORT', '3100')}").split(","),
    allow_methods=["GET", "POST"],
    allow_headers=["*"],
)


DB_DOWN = "The database isn't running. Start it with: make db"

READ_ONLY = "This is the read-only public demo: decisions are not recorded here. Run it locally to try them."


@app.middleware("http")
async def read_only_demo(request, call_next):
    """CPGOS_READ_ONLY=1 (the hosted demo) refuses every write before it reaches a handler or the database.
    Strangers can open the demo; none of them should be able to approve, dispute or clear anything."""
    if request.method not in ("GET", "HEAD", "OPTIONS") and config.get("CPGOS_READ_ONLY", "") == "1":
        from fastapi.responses import JSONResponse
        return JSONResponse(status_code=403, content={"detail": READ_ONLY})
    return await call_next(request)


@app.get("/api/mode")
def mode() -> dict:
    return {"read_only": config.get("CPGOS_READ_ONLY", "") == "1"}


@app.exception_handler(psycopg.OperationalError)
def database_unreachable(_request, exc: psycopg.OperationalError):
    """A stopped database used to surface as a bare 500 on every page. Say what is wrong and how to fix it."""
    from fastapi.responses import JSONResponse
    return JSONResponse(status_code=503, content={"detail": DB_DOWN})


def get_write_conn() -> Iterator[psycopg.Connection]:
    """For human reviews only; the review code switches to the reviewer role inside its transaction."""
    url = config.get("CPGOS_DATABASE_URL")
    if not url:
        raise HTTPException(503, "CPGOS_DATABASE_URL is not set; run `make setup` to create .env")
    with psycopg.connect(url, autocommit=True) as conn:
        yield conn


def get_conn() -> Iterator[psycopg.Connection]:
    url = config.get("CPGOS_DATABASE_URL")
    if not url:
        raise HTTPException(503, "CPGOS_DATABASE_URL is not set; run `make setup` to create .env")
    with psycopg.connect(url, row_factory=dict_row) as conn:
        conn.execute("SET TRANSACTION READ ONLY")
        yield conn


@app.get("/api/health", response_model=s.Health)
def health(conn: psycopg.Connection = Depends(get_conn)) -> s.Health:
    names = [r["name"] for r in conn.execute("SELECT name FROM schema_migration ORDER BY name")]
    return s.Health(database="ok", migrations_applied=names)


# One urgency window for every page: Today said "due in 14 days" while the deadline board drew "21 days: act now"
# (tester report, issue #50). web/lib/deadlines.ts holds the same number; tests/test_api.py checks they agree.
DUE_SOON_DAYS = 21


def _as_of(conn: psycopg.Connection):
    """Deadlines are measured against the financial world's clock, not the wall clock:
    the world ends in 2016, so 'due soon' against today would always be zero."""
    return conn.execute("SELECT coalesce(max(as_of_date), current_date) AS d FROM world_clock").fetchone()["d"]


@app.get("/api/overview", response_model=s.Overview)
def overview(conn: psycopg.Connection = Depends(get_conn)) -> s.Overview:
    as_of = _as_of(conn)
    exp = conn.execute(
        """SELECT
             count(*) FILTER (WHERE status IN ('open','investigating','disputed')) AS open_deductions,
             coalesce(sum(amount) FILTER (WHERE status IN ('open','investigating','disputed')), 0) AS open_deduction_amount,
             count(*) FILTER (WHERE status IN ('open','investigating')
                              AND dispute_deadline BETWEEN %(d)s AND %(d)s::date + %(soon)s) AS deductions_due_soon
           FROM deduction""", {"d": as_of, "soon": DUE_SOON_DAYS}
    ).fetchone()
    cash = conn.execute(
        """SELECT
             (SELECT coalesce(sum(amount), 0) FROM payment)
             - (SELECT coalesce(sum(applied_amount), 0) FROM cash_application WHERE status = 'approved')
               AS unapplied_cash,
             (SELECT count(*) FROM cash_application WHERE status = 'proposed') AS proposed_cash_applications"""
    ).fetchone()
    cov = conn.execute(
        """SELECT
             (SELECT count(*) FROM dataset_version) AS dataset_versions,
             (SELECT count(*) FROM dataset_version WHERE data_origin = 'real') AS real_dataset_versions,
             (SELECT coalesce(sum(observations), 0) FROM sales_series_stats) AS sales_observations,
             (SELECT count(*) FROM product) AS skus,
             (SELECT count(*) FROM store) AS stores,
             (SELECT count(*) FROM source_document) AS source_documents,
             (SELECT count(*) FROM quarantined_row) AS quarantined_rows"""
    ).fetchone()
    return s.Overview(
        exposure=s.Exposure(as_of=as_of, due_soon_days=DUE_SOON_DAYS, **exp, **cash),
        coverage=s.DataCoverage(**cov),
        recent_runs=_runs(conn, limit=10),
    )


def _runs(conn: psycopg.Connection, limit: int) -> list[s.IngestionRun]:
    rows = conn.execute(
        """SELECT r.run_id, d.dataset_key, d.file_name, d.data_origin, r.contract_name,
                  r.contract_version, r.code_version, r.status, r.rows_in, r.rows_loaded,
                  r.rows_quarantined, r.failure_reason, r.scope, r.started_at, r.finished_at
           FROM ingestion_run r JOIN dataset_version d USING (dataset_version_id)
           ORDER BY r.started_at DESC, r.run_id DESC LIMIT %s""",
        (limit,),
    ).fetchall()
    return [s.IngestionRun(**r) for r in rows]


@app.get("/api/ingestion-runs", response_model=list[s.IngestionRun])
def ingestion_runs(limit: int = Query(50, ge=1, le=500), conn: psycopg.Connection = Depends(get_conn)):
    return _runs(conn, limit)


@app.get("/api/datasets", response_model=list[s.DatasetStatus])
def datasets(conn: psycopg.Connection = Depends(get_conn)) -> list[s.DatasetStatus]:
    accepted = {}
    if ACCEPT_PATH.exists():
        accepted = yaml.safe_load(ACCEPT_PATH.read_text()) or {}
    loaded = dict(
        (r["dataset_key"], r["n"])
        # Test fixtures share dataset keys with the real data they imitate, so they
        # are excluded here: "versions loaded" must never count a fixture as real data.
        for r in conn.execute(
            """SELECT dataset_key, count(*) AS n FROM dataset_version
               WHERE data_origin <> 'test_fixture' GROUP BY dataset_key"""
        )
    )
    out = []
    for key, spec in load_registry().items():
        # Look inside subfolders: CORD keeps its files in cord/data/ and cord/images/ (shown as "Missing" before).
        present = spec.raw_dir.exists() and any(p.is_file() for p in spec.raw_dir.rglob("*"))
        if spec.method == "bundled":
            present = True
        out.append(s.DatasetStatus(
            key=key, title=spec.title, origin=spec.origin, method=spec.method,
            license=spec.license, license_verified=spec.license_verified,
            license_accepted=accepted.get(key) is True or spec.method == "bundled",
            files_present=present, versions_loaded=loaded.get(key, 0),
            landing_page=spec.landing_page,
        ))
    return out


_DEDUCTION_SQL = """
    SELECT d.deduction_id, d.claim_number, p.name AS partner, c.code, c.code_family,
           d.amount, d.deduction_date, d.dispute_deadline,
           (d.dispute_deadline - %(as_of)s::date) AS days_to_deadline, d.status,
           st.external_code AS store, d.raw_reason,
           a.verdict, a.rule, a.supported_amount, a.recoverable_amount,
           a.engine_version, a.evidence, a.calculation_id, a.created_at AS assessed_at
    FROM deduction d
    JOIN trading_partner p USING (partner_id)
    LEFT JOIN deduction_code c USING (deduction_code_id)
    LEFT JOIN store st ON st.store_id = d.store_id
    LEFT JOIN LATERAL (SELECT * FROM deduction_assessment x WHERE x.deduction_id = d.deduction_id
                       ORDER BY x.assessment_id DESC LIMIT 1) a ON true
"""


@app.get("/api/deductions", response_model=list[s.Deduction])
def deductions(
    status: str | None = Query(None, pattern="^[a-z_]+$"),
    verdict: str | None = Query(None, pattern="^[a-z_]+$"),
    order: str = Query("priority", pattern="^(priority|deadline|amount)$"),
    limit: int = Query(100, ge=1, le=1000),
    conn: psycopg.Connection = Depends(get_conn),
):
    """The deduction queue. order=priority uses the engine's own queue rule
    (cpgos.finance.deductions.priority_key), so the UI and the evaluation rank
    claims identically."""
    as_of = _as_of(conn)
    rows = conn.execute(
        _DEDUCTION_SQL + """
        WHERE (%(status)s::text IS NULL OR d.status = %(status)s)
          AND (%(verdict)s::text IS NULL OR a.verdict = %(verdict)s)""",
        {"status": status, "verdict": verdict, "as_of": as_of},
    ).fetchall()

    def as_assessment(r):
        return ded.Assessment(r["deduction_id"], r["claim_number"], r["code"] or "", r["raw_reason"] or "", r["amount"],
                              r["deduction_date"], r["dispute_deadline"], r["verdict"] or "needs_evidence", r["rule"] or "",
                              r["supported_amount"], r["recoverable_amount"] or 0)

    ranked = {a.deduction_id: i for i, a in enumerate(ded.queue([as_assessment(r) for r in rows], as_of), start=1)}
    for r in rows:
        r["priority_rank"] = ranked[r["deduction_id"]] if r["verdict"] else None
    if order == "priority":
        rows.sort(key=lambda r: (r["priority_rank"] is None, r["priority_rank"] or 0))
    elif order == "deadline":
        rows.sort(key=lambda r: (r["dispute_deadline"] is None, r["dispute_deadline"] or as_of, -r["amount"]))
    else:
        rows.sort(key=lambda r: (-r["amount"], r["deduction_id"]))
    return [s.Deduction(**r) for r in rows[:limit]]


@app.get("/api/deductions/{deduction_id}", response_model=s.DeductionDetail)
def deduction_detail(deduction_id: int, conn: psycopg.Connection = Depends(get_conn)):
    r = conn.execute(_DEDUCTION_SQL + " WHERE d.deduction_id = %(id)s",
                     {"id": deduction_id, "as_of": _as_of(conn)}).fetchone()
    if r is None:
        raise HTTPException(404, f"No deduction {deduction_id}")
    return s.DeductionDetail(**r)


@app.get("/api/finance/cash-application", response_model=s.CashAppSummary)
def cash_application(limit: int = Query(50, ge=1, le=500), conn: psycopg.Connection = Depends(get_conn)):
    counts = conn.execute(
        f"""WITH cash AS (
               SELECT r.remittance_line_id FROM remittance_line r
               WHERE {CASH_LINE_SQL}),
           latest AS (
               SELECT DISTINCT ON (remittance_line_id) remittance_line_id, cash_application_id, status, applied_amount
               FROM cash_application ORDER BY remittance_line_id, cash_application_id DESC),
           people AS (
               SELECT (payload->>'cash_application_id')::bigint AS cash_application_id, action FROM audit_event
               WHERE actor_type = 'human' AND action IN ('cash_approve', 'cash_reject'))
           SELECT count(*) AS cash_lines,
                  count(*) FILTER (WHERE l.status = 'approved' AND p.action IS NULL) AS auto_applied,
                  count(*) FILTER (WHERE p.action = 'cash_approve') AS approved_by_person,
                  count(*) FILTER (WHERE p.action = 'cash_reject') AS rejected_by_person,
                  count(*) FILTER (WHERE l.status = 'proposed') AS in_review,
                  count(*) FILTER (WHERE l.status IS NULL OR l.status NOT IN ('approved', 'proposed')) AS unmatched,
                  coalesce(sum(l.applied_amount) FILTER (WHERE l.status = 'approved'), 0) AS applied_amount
           FROM cash c LEFT JOIN latest l USING (remittance_line_id)
           LEFT JOIN people p ON p.cash_application_id = l.cash_application_id""").fetchone()
    unapplied = conn.execute(
        """SELECT (SELECT coalesce(sum(amount), 0) FROM payment)
                - (SELECT coalesce(sum(applied_amount), 0) FROM cash_application WHERE status = 'approved') AS u""").fetchone()["u"]
    parts = conn.execute(
        f"""SELECT coalesce(sum(r.net_amount) FILTER (WHERE {CASH_LINE_SQL}), 0)
                   - coalesce((SELECT sum(applied_amount) FROM cash_application WHERE status = 'approved'), 0) AS not_posted,
                   -coalesce(sum(r.net_amount) FILTER (WHERE NOT ({CASH_LINE_SQL})), 0) AS deducted
            FROM remittance_line r""").fetchone()
    review = conn.execute(
        """SELECT r.remittance_line_id, p.payment_reference, p.payment_date, r.raw_invoice_ref, r.net_amount AS amount,
                  i.invoice_number AS suggested_invoice, c.confidence, c.match_explanation AS explanation,
                  i.total_amount AS invoice_amount, i.invoice_date
           FROM cash_application c
           JOIN remittance_line r USING (remittance_line_id) JOIN payment p USING (payment_id)
           LEFT JOIN invoice i USING (invoice_id)
           WHERE c.status = 'proposed'
           ORDER BY r.net_amount DESC LIMIT %s""", (limit,)).fetchall()
    unmatched = conn.execute(
        f"""SELECT r.remittance_line_id, p.payment_reference, p.payment_date, r.raw_invoice_ref, r.net_amount AS amount,
                  NULL AS suggested_invoice, NULL::numeric AS confidence, NULL::jsonb AS explanation
           FROM remittance_line r JOIN payment p USING (payment_id)
           WHERE {CASH_LINE_SQL}
             AND NOT EXISTS (SELECT 1 FROM cash_application c WHERE c.remittance_line_id = r.remittance_line_id
                             AND c.status IN ('approved', 'proposed'))
           ORDER BY r.net_amount DESC LIMIT %s""", (limit,)).fetchall()
    return s.CashAppSummary(**counts, unapplied_cash=unapplied, not_posted_amount=parts["not_posted"],
                            deducted_on_remittances=parts["deducted"],
                            review_queue=[s.CashAppItem(**r) for r in review],
                            unmatched_lines=[s.CashAppItem(**r) for r in unmatched])


@app.get("/api/evaluation/latest", response_model=s.EvaluationReport | None)
def latest_evaluation(kind: str = Query("phase2a", pattern="^[a-z0-9_]+$"), conn: psycopg.Connection = Depends(get_conn)):
    """The most recent stored evaluation. Produced by `make eval-recon`; never computed here,
    so a page load cannot run the engines or touch the answer key beyond reading a report."""
    r = conn.execute(
        """SELECT report_id, kind, code_version, created_at, body FROM eval.report
           WHERE kind = %s ORDER BY report_id DESC LIMIT 1""", (kind,)).fetchone()
    if r and kind == "phase2a":
        from pydantic import ValidationError
        try:
            s.Phase2aDeductions.model_validate(r["body"].get("deductions") or {})
        except ValidationError:
            raise HTTPException(409, f"report {r['report_id']} was written by older code; run: make eval-recon") from None
    return s.EvaluationReport(**r) if r else None


GRANULARITY = Query(None, pattern="^(day|week)$")


def _granularity(conn: psycopg.Connection, requested: str | None) -> str | None:
    """Never mix daily and weekly rows in one answer: that would double-count units.

    When not requested, use the finest granularity present.
    """
    if requested:
        return requested
    row = conn.execute(
        """SELECT granularity FROM sales_series_stats GROUP BY granularity
           ORDER BY (granularity = 'day') DESC LIMIT 1"""
    ).fetchone()
    return row["granularity"] if row else None


@app.get("/api/sales/series-keys", response_model=list[s.SeriesKey])
def series_keys(
    limit: int = Query(50, ge=1, le=500),
    granularity: str | None = GRANULARITY,
    conn: psycopg.Connection = Depends(get_conn),
):
    g = _granularity(conn, granularity)
    if g is None:
        return []
    rows = conn.execute(
        """SELECT p.sku_code, st.external_code AS store, x.granularity, p.category,
                  x.observations, x.total_units
           FROM sales_series_stats x
           JOIN product p USING (sku_id) JOIN store st USING (store_id)
           WHERE x.granularity = %s
           ORDER BY x.total_units DESC LIMIT %s""",
        (g, limit),
    ).fetchall()
    return [s.SeriesKey(**r) for r in rows]


@app.get("/api/sales/series", response_model=s.SalesSeries)
def sales_series(
    sku_code: str = Query(..., max_length=64),
    store: str = Query(..., max_length=32),
    granularity: str | None = GRANULARITY,
    conn: psycopg.Connection = Depends(get_conn),
):
    g = _granularity(conn, granularity)
    rows = conn.execute(
        """SELECT o.obs_date, o.units, o.shelf_price, o.promo_flag, o.promo_flag_source, d.data_origin
           FROM sales_observation o
           JOIN product p USING (sku_id) JOIN store st USING (store_id)
           JOIN dataset_version d USING (dataset_version_id)
           WHERE p.sku_code = %s AND st.external_code = %s AND o.granularity = %s
           ORDER BY o.obs_date""",
        (sku_code, store, g),
    ).fetchall()
    if not rows:
        raise HTTPException(404, f"No {g or ''} sales for {sku_code} at {store}".replace("  ", " "))
    origins = {r["data_origin"] for r in rows}
    return s.SalesSeries(
        sku_code=sku_code, store=store, granularity=g,
        data_origin=next(iter(origins)) if len(origins) == 1 else "mixed",
        points=[s.SalesPoint(**r) for r in rows],  # extra keys are ignored
    )


# ---------- document review (fix 4) ----------

from pathlib import Path  # noqa: E402

from fastapi.responses import FileResponse  # noqa: E402
from pydantic import BaseModel  # noqa: E402

from cpgos.documents import review  # noqa: E402

RAW_ROOT = Path(config.get("CPGOS_RAW_ROOT") or Path(__file__).resolve().parents[2] / "data" / "raw")


class ReviewIn(BaseModel):
    action: str
    reviewer: str
    value: str | None = None
    note: str | None = None


@app.get("/api/documents/regression")
def documents_regression(conn: psycopg.Connection = Depends(get_conn)):
    """The current routing rule replayed on every value a person confirmed (pure replay, no model calls)."""
    from cpgos.documents import regression
    out = regression.summary(regression.check(regression.cases(conn)))
    out["not_replayable_yet"] = regression.without_inputs(conn)
    return out


def _boxes(view: dict) -> list[dict]:
    """Where each field sits on the page (fractions of width and height), and whether it waits for a person:
    the decision's box, else the first reader that located the field, as the workbench draws it."""
    out = []
    for f in view["fields"]:
        box = f.get("bbox") or next((r["bbox"] for r in view["readings"] if r["field"] == f["field"] and r.get("bbox")), None)
        if box:
            waiting = f["status"] == "review" and not f.get("review")
            out.append({"field": f["field"], "status": "review" if waiting else "accepted" if f["status"] == "accepted" else "done",
                        "bbox": [round(float(v), 4) for v in box]})
    return out


@app.get("/api/documents/queue")
def document_queue(limit: int = Query(50, ge=1, le=500), boxes: bool = Query(False),
                   conn: psycopg.Connection = Depends(get_conn)):
    """With boxes=true each invoice also carries its field boxes, so the queue can show where the work is."""
    items = review.queue(conn, limit)
    if boxes:
        for it in items:
            v = review.document_view(conn, it["source_document_id"])
            it["boxes"] = _boxes(v) if v else []
    return items


@app.get("/api/documents/{document_id}")
def document_detail(document_id: int, conn: psycopg.Connection = Depends(get_conn)):
    v = review.document_view(conn, document_id)
    if v is None:
        raise HTTPException(404, f"No document {document_id}")
    v["image_url"] = f"/api/documents/{document_id}/image"
    return v


@app.get("/api/documents/{document_id}/image")
def document_image(document_id: int, conn: psycopg.Connection = Depends(get_conn)):
    r = conn.execute("SELECT storage_key, mime_type FROM source_document WHERE source_document_id = %s",
                     (document_id,)).fetchone()
    if r is None:
        raise HTTPException(404, f"No document {document_id}")
    path = (RAW_ROOT / r["storage_key"]).resolve()
    if not path.is_relative_to(RAW_ROOT.resolve()) or not path.is_file():   # storage keys never leave data/raw
        raise HTTPException(404, "document image not available on this machine")
    return FileResponse(path, media_type=r["mime_type"] or "application/octet-stream")


@app.post("/api/documents/{document_id}/fields/{field_name}/review")
def document_review(document_id: int, field_name: str, body: ReviewIn,
                    conn: psycopg.Connection = Depends(get_write_conn)):
    try:
        return review.submit(conn, document_id, field_name, body.action, body.reviewer, body.value, body.note)
    except review.ReviewError as e:
        raise HTTPException(400, str(e)) from None


@app.get("/api/evaluation/routing-history")
def routing_history(conn: psycopg.Connection = Depends(get_conn)):
    """Every complete one-time holdout score of the invoice routing rule, oldest first: the story of the rule."""
    out = []
    for r in conn.execute("""SELECT report_id, created_at, body FROM eval.report WHERE kind = 'routing_holdout'
                             ORDER BY report_id"""):
        b = r["body"]
        w = b.get("with_third_reader") or b.get("with_claude") or {}
        if not isinstance(w, dict) or "accepted_correct" not in w:
            continue                                   # incomplete runs are never shown as results
        out.append({"report_id": r["report_id"], "created_at": r["created_at"], "policy": b.get("policy"),
                    "rounds": b.get("rounds"), "invoices": b.get("invoices"),
                    "accepted_correct": w["accepted_correct"], "straight_through": w["straight_through"],
                    "straight_through_complete": w.get("straight_through_complete_invoices"),
                    "review_fields_per_invoice": w.get("review_fields_per_invoice"),
                    "wrong": (w["accepted_correct"]["n"] - w["accepted_correct"]["k"])})
    # One result per rule version: the latest complete score of each.
    latest = {}
    for x in out:
        latest[x["policy"]] = x
    return sorted(latest.values(), key=lambda x: x["report_id"])


# ---------- finance decisions (fix 4) ----------

from cpgos.finance import review as finance_review  # noqa: E402


class DecisionIn(BaseModel):
    action: str
    reviewer: str
    note: str | None = None


@app.post("/api/cash/{remittance_line_id}/review")
def cash_review(remittance_line_id: int, body: DecisionIn, conn: psycopg.Connection = Depends(get_write_conn)):
    try:
        return finance_review.decide_cash(conn, remittance_line_id, body.action, body.reviewer, body.note)
    except finance_review.DecisionError as e:
        raise HTTPException(400, str(e)) from None


@app.post("/api/deductions/{deduction_id}/review")
def deduction_review(deduction_id: int, body: DecisionIn, conn: psycopg.Connection = Depends(get_write_conn)):
    try:
        return finance_review.decide_deduction(conn, deduction_id, body.action, body.reviewer, body.note)
    except finance_review.DecisionError as e:
        raise HTTPException(400, str(e)) from None


# ---------- Today: money flow ----------

@app.get("/api/overview/flow", response_model=s.MoneyFlow)
def money_flow(conn: psycopg.Connection = Depends(get_conn)) -> s.MoneyFlow:
    """Cash paid splits by who posted it; deductions taken split by what is left to do. Disjoint streams."""
    as_of = _as_of(conn)
    cash = conn.execute(
        f"""WITH latest AS (
               SELECT DISTINCT ON (remittance_line_id) remittance_line_id, cash_application_id, status
               FROM cash_application ORDER BY remittance_line_id, cash_application_id DESC),
           people AS (
               SELECT DISTINCT (payload->>'cash_application_id')::bigint AS cash_application_id FROM audit_event
               WHERE actor_type = 'human' AND action = 'cash_approve'),
           lines AS (
               SELECT r.net_amount AS amount,
                      CASE WHEN l.status = 'approved' AND p.cash_application_id IS NULL THEN 'engine'
                           WHEN l.status = 'approved' THEN 'person'
                           WHEN l.status = 'proposed' THEN 'waiting'
                           ELSE 'unmatched' END AS key
               FROM remittance_line r LEFT JOIN latest l USING (remittance_line_id)
               LEFT JOIN people p ON p.cash_application_id = l.cash_application_id
               WHERE {CASH_LINE_SQL})
           SELECT key, coalesce(sum(amount), 0) AS amount, count(*) AS count FROM lines GROUP BY key""").fetchall()
    ded = conn.execute(
        """WITH a AS (
               SELECT DISTINCT ON (deduction_id) deduction_id, verdict, recoverable_amount
               FROM deduction_assessment ORDER BY deduction_id, assessment_id DESC),
           d AS (
               SELECT d.amount, a.recoverable_amount,
                      CASE WHEN d.status NOT IN ('open', 'investigating') THEN 'decided'
                           WHEN d.dispute_deadline < %s THEN 'closed'
                           WHEN a.verdict IN ('invalid', 'partially_valid') THEN 'dispute'
                           WHEN a.verdict = 'valid' THEN 'valid'
                           ELSE 'evidence' END AS key
               FROM deduction d LEFT JOIN a USING (deduction_id))
           SELECT key, coalesce(sum(amount), 0) AS amount, count(*) AS count,
                  coalesce(sum(recoverable_amount), 0) AS recoverable FROM d GROUP BY key""", (as_of,)).fetchall()
    order_c = ["engine", "person", "waiting", "unmatched"]
    order_d = ["dispute", "evidence", "valid", "closed", "decided"]
    return s.MoneyFlow(as_of=as_of,
                       cash=sorted([s.FlowStream(**r) for r in cash], key=lambda x: order_c.index(x.key)),
                       deductions=sorted([s.FlowStream(**r) for r in ded], key=lambda x: order_d.index(x.key)))



# ---------- investigations (Phase 3) ----------

from cpgos.agent import cases as agent_cases  # noqa: E402


@app.get("/api/cases")
def cases_queue(action: str | None = Query(None, pattern="^(accept|dispute|request)$"),
                conn: psycopg.Connection = Depends(get_conn)):
    return agent_cases.queue(conn, action)


@app.get("/api/cases/{case_id}")
def case_detail(case_id: int, conn: psycopg.Connection = Depends(get_conn)):
    d = agent_cases.detail(conn, case_id)
    if d is None:
        raise HTTPException(404, f"no case {case_id}")
    return d


@app.post("/api/cases/{case_id}/decision")
def case_decision(case_id: int, body: DecisionIn, conn: psycopg.Connection = Depends(get_write_conn)):
    try:
        return agent_cases.decide(conn, case_id, body.action, body.reviewer, body.note)
    except agent_cases.CaseError as e:
        raise HTTPException(400, str(e)) from None


from cpgos.finance import stp as stp_mod  # noqa: E402
from cpgos.finance.cashapp import ENGINE_VERSION as CASH_ENGINE  # noqa: E402


@app.get("/api/stp")
def stp_status(conn: psycopg.Connection = Depends(get_conn)) -> dict:
    """Addition 11: each posting lane's earned autonomy for the running engine version, read from the
    database's own gate (stp_lane_status), so the screen shows exactly what the gate will decide."""
    lanes = []
    for l in stp_mod.overview(conn, CASH_ENGINE):
        lanes.append({"lane": l["lane"], "description": l["description"], "mode": l["mode"],
                      "max_error_rate": float(l["max_error_rate"]), "confidence": float(l["confidence"]),
                      "audit_rate": float(l["audit_rate"]), "window_size": l["window_size"],
                      "reviews": l["reviews"], "errors": l["errors"], "upper_bound": float(l["upper_bound"]),
                      "reversals": l["reversals"], "is_open": l["is_open"], "reviews_needed": l["reviews_needed"],
                      "routed": l["routed"], "updated_by": l["updated_by"], "updated_at": str(l["updated_at"])})
    return {"engine_version": CASH_ENGINE, "lanes": lanes}


from cpgos.monitor import alarms as drift_alarms  # noqa: E402


class ClearIn(BaseModel):
    reviewer: str
    note: str


@app.get("/api/drift")
def drift_status(conn: psycopg.Connection = Depends(get_conn)) -> dict:
    """Open drift alarms (a cash alarm holds the gate) and the latest stored monitor evaluation."""
    open_ = [{**a, "checked_through": str(a["checked_through"]), "raised_at": str(a["raised_at"])}
             for a in drift_alarms.open_alarms(conn)]
    rep = conn.execute("""SELECT report_id, kind, body FROM eval.report WHERE kind IN ('drift_fresh', 'drift_design')
                          ORDER BY (kind = 'drift_fresh') DESC, report_id DESC LIMIT 1""").fetchone()
    return {"open": open_, "holds_cash": any(a["stream"] == "cash" for a in open_),
            "evaluation": None if not rep else {"report_id": rep["report_id"], "kind": rep["kind"],
                                                "false_alarms": rep["body"].get("false_alarms"),
                                                "detection": {k: {kk: v[kk] for kk in ("stream", "rolls", "detected", "days_to_alarm")}
                                                              for k, v in (rep["body"].get("detection") or {}).items()}}}


@app.post("/api/drift/{alarm_id}/clear")
def drift_clear(alarm_id: int, body: ClearIn, conn: psycopg.Connection = Depends(get_write_conn)):
    try:
        return drift_alarms.clear(conn, alarm_id, body.reviewer, body.note)
    except drift_alarms.AlarmError as e:
        raise HTTPException(400, str(e)) from None


# ---------- Phase 5: forecasts (precomputed by `make forecast-publish`; read-only here) ----------

import json  # noqa: E402
import numpy as _np  # noqa: E402
from functools import lru_cache as _lru  # noqa: E402

_PUBLISHED = Path(__file__).resolve().parents[2] / "data" / "processed" / "forecast" / "published.npz"
_REPORTS = Path(__file__).resolve().parents[2] / "reports"


@_lru(maxsize=2)
def _forecasts(mtime: float):
    z = _np.load(_PUBLISHED, allow_pickle=False)
    d = {k: z[k] for k in z.files}
    d["index"] = {(str(i), str(s)): n for n, (i, s) in enumerate(zip(d["item"], d["store"]))}
    m = list(d["methods"])
    d["lg"], d["ses"] = m.index("lgbm"), m.index("ses")
    return d


def _fc():
    if not _PUBLISHED.exists():
        raise HTTPException(404, "no published forecasts yet: run make forecast-publish")
    return _forecasts(_PUBLISHED.stat().st_mtime)


def _num(a):
    return [None if not _np.isfinite(x) else round(float(x), 3) for x in a]


def _brief(d, n):
    r = d["test_rmsse"][n]
    # "class" describes the last year (what a planner means); "class_scored" is over all training weeks, the
    # convention the reported per-class results and the 80% ranges use (decision 106).
    recent = d["cls_recent"] if "cls_recent" in d else d["cls"]
    return {"item": str(d["item"][n]), "store": str(d["store"][n]), "dept": str(d["dept"][n]), "class": str(recent[n]),
            "class_scored": str(d["cls"][n]),
            "dollars": round(float(d["dollars"][n]), 2),
            "lgbm_rmsse": None if not _np.isfinite(r[d["lg"]]) else round(float(r[d["lg"]]), 3),
            "ses_rmsse": None if not _np.isfinite(r[d["ses"]]) else round(float(r[d["ses"]]), 3)}


@app.get("/api/forecast/summary")
def forecast_summary() -> dict:
    d = _fc()
    rep = lambda name: json.loads((_REPORTS / name).read_text()) if (_REPORTS / name).exists() else None
    test = rep(f"{str(d['version'])}_test.json")
    cls, counts = (d["cls_recent"] if "cls_recent" in d else d["cls"]), {}
    for c in ("smooth", "erratic", "intermittent", "lumpy", "no_sales"):
        counts[c] = int((cls == c).sum())
    return {"version": str(d["version"]), "gbm": str(d["gbm"]), "series": int(len(d["item"])), "classes": counts,
            "stores": sorted({str(s) for s in d["store"]}), "test": test, "intervals": rep(f"{str(d['version'])}_intervals.json"),
            "test_weeks": [str(d["weeks"][52]), str(d["weeks"][-1])], "future_weeks": [str(x) for x in d["future_weeks"][[0, -1]]],
            "sample_test": _sample_test(rep("prophet-1.0.0_test.json"))}


def _sample_test(r: dict | None) -> dict | None:
    """Prophet vs LightGBM on the stratified 3,000-series sample (docs/decisions.md 132), without the
    per-series id list the report keeps for auditing."""
    if r is None:
        return None
    keep = ("lgbm", "prophet", "ses", "seasonal_naive", "auto_arima")
    return {"sample": r["sample"], "sample_by_class": r["sample_by_class"], "verdict": r["verdict"],
            "test_weeks": r["test_weeks"], "paired": {"lgbm_vs_prophet": r["paired"]["lgbm_vs_prophet"]},
            "scores": {k: {"wrmsse": r["scores"][k]["wrmsse"], "series_scored": r["scores"][k]["series_scored"]}
                       for k in keep if k in r["scores"]}}


@app.get("/api/forecast/find")
def forecast_find(q: str = Query("", max_length=40), store: str = Query("", max_length=8),
                  cls: str = Query("", max_length=16), sort: str = Query("dollars", pattern="^(dollars|win|loss)$"),
                  limit: int = Query(20, ge=1, le=100)) -> list[dict]:
    """Search series by item code, store and demand class. sort=win: where LightGBM beat smoothing most on
    the test weeks; sort=loss: where it lost most (shown on purpose, not hidden)."""
    d = _fc()
    m = _np.ones(len(d["item"]), dtype=bool)
    if q:
        m &= _np.char.find(_np.char.upper(d["item"].astype(str)), q.upper()) >= 0
    if store:
        m &= d["store"] == store
    if cls:
        m &= (d["cls_recent"] if "cls_recent" in d else d["cls"]) == cls
    idx = _np.where(m)[0]
    if sort == "dollars":
        key = -d["dollars"][idx]
    else:
        idx = idx[d["dollars"][idx] > 0]                      # series that sold something in the last year
        # Weighted by dollar sales, as the headline metric is: a $5-a-year item's big relative miss costs
        # nothing, so ranking by raw error difference filled "lost most" with dead items.
        gain = _np.nan_to_num(d["test_rmsse"][idx, d["ses"]] - d["test_rmsse"][idx, d["lg"]]) * d["dollars"][idx]
        key = -gain if sort == "win" else gain
    return [_brief(d, int(n)) for n in idx[_np.argsort(key, kind="stable")[:limit]]]


@app.get("/api/forecast/series")
def forecast_series(item: str = Query(..., max_length=40), store: str = Query(..., max_length=8)) -> dict:
    d = _fc()
    n = d["index"].get((item, store))
    if n is None:
        raise HTTPException(404, f"no series {item} at {store}")
    methods = [str(x) for x in d["methods"]]
    return {**_brief(d, n), "weeks": [str(x) for x in d["weeks"]], "future_weeks": [str(x) for x in d["future_weeks"]],
            "history": _num(d["history"][n]), "actual": _num(d["actual"][n]), "price": _num(d["price"][n]),
            "test": {k: _num(d["test_fc"][n, j]) for j, k in enumerate(methods)},
            "test_rmsse": {k: (None if not _np.isfinite(d["test_rmsse"][n, j]) else round(float(d["test_rmsse"][n, j]), 3))
                           for j, k in enumerate(methods)},
            "test_lo": _num(d["test_lo"][n]), "test_hi": _num(d["test_hi"][n]),
            "future": _num(d["future"][n]), "future_lo": _num(d["future_lo"][n]), "future_hi": _num(d["future_hi"][n])}


# ---------- Addition 10: promotion evidence (published by scripts/promo.py; read-only here) ----------

_PROMO = Path(__file__).resolve().parents[2] / "data" / "processed" / "forecast" / "promo_events.npz"


@_lru(maxsize=2)
def _promo(mtime: float):
    z = _np.load(_PROMO, allow_pickle=False)
    return {k: z[k] for k in z.files}


@app.get("/api/promo/evidence")
def promo_evidence(dept: str = Query("", max_length=20)) -> dict:
    """Every controlled price cut (depth, lift) in a department, or all of them; the planner computes payback
    at the margin the user picks. Points are sorted by week for a stable order."""
    if not _PROMO.exists():
        raise HTTPException(404, "no promotion evidence published yet: run make promo-publish")
    e = _promo(_PROMO.stat().st_mtime)
    m = e["dept"] == dept if dept else _np.ones(len(e["dept"]), dtype=bool)
    rep = _REPORTS / "promo-1.0.0_test.json"
    depts = {}
    for dname in _np.unique(e["dept"]):
        depts[str(dname)] = int((e["dept"] == dname).sum())
    return {"dept": dept, "count": int(m.sum()), "depts": depts,
            "depth": [round(float(x), 3) for x in e["depth"][m]], "lift": [round(float(x), 3) for x in e["lift"][m]],
            "week": [str(x) for x in e["week"][m]], "item": [str(x) for x in e["item"][m]], "store": [str(x) for x in e["store"][m]],
            "temporary": [bool(x) for x in e["temporary"][m]],
            "test": json.loads(rep.read_text()) if rep.exists() else None,
            "recommender": _file("promo-rec-1.0.0_test.json")}         # decision 144, scored once


# ---------- Today: the proof wall (every scored result, read from stored reports; nothing typed by hand) ----------

def _latest(conn, kind: str):
    r = conn.execute("SELECT report_id, body FROM eval.report WHERE kind = %s ORDER BY report_id DESC LIMIT 1",
                     (kind,)).fetchone()
    return (r["report_id"], r["body"]) if r else (None, None)


def _file(name: str):
    p = _REPORTS / name
    return json.loads(p.read_text()) if p.exists() else None


def proof_cards(conn) -> list[dict]:
    cards = []
    rid, b = _latest(conn, "routing_holdout")
    if b and b.get("with_third_reader", {}).get("accepted_correct"):
        a = b["with_third_reader"]["accepted_correct"]
        cards.append({"key": "invoices", "title": "Invoice fields read right", "href": "/documents",
                      "visual": {"type": "ring", "k": a["k"], "n": a["n"]},
                      "method": f"Values accepted without review, on invoice layouts held out of development (report {rid})."})
    rid, b = _latest(conn, "phase2a")
    if b:
        f = b["cash_application"]["full"]
        cards.append({"key": "cash", "title": "Payments matched automatically", "href": "/finance",
                      "visual": {"type": "ring", "k": f["auto_precision"]["k"], "n": f["auto_applied"]["n"],
                                 "wrong": f["false_match_rate"]["k"]},
                      "method": f"{f['auto_applied']['k']} of {f['auto_applied']['n']} payment lines posted with no person, "
                                f"{f['false_match_rate']['k']} wrong (report {rid})."})
    rid, b = _latest(conn, "agent_seeds")
    if b:
        a = b["all_regions"]
        cards.append({"key": "agent", "title": "Valid claims wrongly disputed", "href": "/investigation",
                      "visual": {"type": "dots", "left": a["engine"]["false_disputes"]["k"], "left_label": "rules engine",
                                 "right": a["agent"]["false_disputes"]["k"], "right_label": "investigation agent",
                                 "p": a["paired"]["false_disputes"]["p_value"]},
                      "method": f"Same claims across {b['worlds']} held-out simulated ledgers; each count is a valid claim disputed in error (report {rid})."})
    rid, b = _latest(conn, "codes")
    if b and b.get("heldout2"):
        a = b["heldout2"]["accuracy"]
        cards.append({"key": "reasons", "title": "Deduction reasons understood", "href": "/evaluation",
                      "visual": {"type": "ring", "k": a["k"], "n": a["n"]},
                      "method": f"Reason wordings held out of development, fixed before scoring (report {rid})."})
    rid, b = _latest(conn, "stp_fresh")
    if b:
        r = b["results"]
        cards.append({"key": "budget", "title": "Incorrect postings under a silent fault", "href": "/",
                      "visual": {"type": "versus", "left": r["fault_5pct"]["wrong_posted_no_gate"]["median"], "left_label": "no gate",
                                 "right": r["fault_5pct"]["wrong_posted_with_gate"]["median"], "right_label": "error budget",
                                 "unit": "wrong postings"},
                      "method": f"A silent 5% fault on {b['lines']:,} lines across 8 held-out simulated ledgers, {b['runs']} replays (report {rid})."})
    rid, b = _latest(conn, "drift_fresh")
    if b:
        det = b["detection"].values()
        fa = sum(v["episodes"] for k, v in b["false_alarms"].items() if k != "prices")
        cards.append({"key": "drift", "title": "Input changes caught", "href": "/",
                      "visual": {"type": "ring", "k": sum(d["detected"] for d in det), "n": sum(d["rolls"] for d in det),
                                 "note": f"{fa} false alarms"},
                      "method": f"Five injected input changes across 8 held-out simulated ledgers; false alarms on cash and claims: {fa} (report {rid})."})
    f = _file("forecast-1.0.0_test.json")
    if f:
        cards.append({"key": "forecast", "title": "Demand forecast error", "href": "/planning",
                      "visual": {"type": "versus", "left": round(f["scores"]["ses"]["wrmsse"], 3), "left_label": "smoothing",
                                 "right": round(f["scores"]["lgbm"]["wrmsse"], 3), "right_label": "LightGBM", "lower_better": True,
                                 "unit": "error"},
                      "method": f"{f['series']:,} Walmart M5 series, final 8 weeks, scored once after the model was frozen."})
    i = _file("forecast-1.0.0_intervals.json")
    if i:
        cards.append({"key": "ranges", "title": "Weeks inside the 80% range", "href": "/planning",
                      "visual": {"type": "ring", "k": round(i["test_coverage"] * 1000), "n": 1000, "target": 0.8},
                      "method": "Ranges calibrated on earlier weeks only; a well-calibrated 80% range should contain about 80%."})
    p = _file("promo-1.0.0_test.json")
    if p:
        cards.append({"key": "promo", "title": "Promotion lift prediction", "href": "/promotions",
                      "visual": {"type": "versus", "left": p["mae"]["zero"], "left_label": "no-lift baseline",
                                 "right": p["mae"]["model"], "right_label": "model", "lower_better": True, "honest_no": True,
                                 "unit": "error"},
                      "method": f"{p['test_cuts']} held-out price cuts, scored once. The model did not beat the no-lift baseline, so it is not used for recommendations."})
    a = _file("anomaly-1.0.0_test.json")
    if a:
        d = a["detectors"][a.get("chosen", "neg_binomial")]
        cards.append({"key": "lost", "title": "Lost-sales value detected", "href": "/lost-sales",
                      "visual": {"type": "ring", "k": round(d["caught_dollar_weighted"] * 1000), "n": 1000,
                                 "note": f"{d['flag_rate_on_real_weeks'] * 100:.1f}% of real weeks flagged"},
                      "method": f"{a['planted']:,} test stock-outs inserted into the final 8 M5 weeks, scored once. Weekly data cannot detect stock-outs of slow sellers."})
    return cards


@app.get("/api/proof")
def proof(conn: psycopg.Connection = Depends(get_conn)) -> list[dict]:
    return proof_cards(conn)


from cpgos.agent.picture import picture as _case_picture  # noqa: E402


@app.get("/api/cases/{case_id}/picture")
def case_picture(case_id: int, conn: psycopg.Connection = Depends(get_conn)):
    """The case's evidence on a time line, read with the agent's own role (what it saw, nothing more)."""
    d = _case_picture(conn, case_id)
    if d is None:
        raise HTTPException(404, f"no case {case_id}")
    return d


from cpgos.agent.evidence_panel import evidence_panel as _evidence_panel  # noqa: E402


@app.get("/api/cases/{case_id}/evidence")
def case_evidence(case_id: int, conn: psycopg.Connection = Depends(get_conn)):
    """Evidence retrieval (docs/decisions.md 123): a ranked search over the case's claim, with why each
    record matched."""
    d = _evidence_panel(conn, case_id)
    if d is None:
        raise HTTPException(404, f"no case {case_id}")
    return d


from cpgos import context as _context  # noqa: E402


@app.get("/api/cases/{case_id}/context")
def case_context(case_id: int, as_of: date | None = Query(None, description="YYYY-MM-DD; default: the day the claim arrived"),
                 conn: psycopg.Connection = Depends(get_conn)):
    """What the agent may know about this case as of a day, with freshness per source (docs/decisions.md 142)."""
    d = _context.assemble(conn, case_id, as_of)
    if d is None:
        raise HTTPException(404, f"no case {case_id}")
    return d


from cpgos.agent import audit as _audit  # noqa: E402


@app.get("/api/cases/{case_id}/audit")
def case_audit(case_id: int, conn: psycopg.Connection = Depends(get_conn)):
    """Everything behind one case, for an auditor: run and step, inputs, versions, checks, people (decision 143)."""
    d = _audit.export(conn, case_id)
    if d is None:
        raise HTTPException(404, f"no case {case_id}")
    return d


@_lru(maxsize=1)
def _stp_items(_key: str):
    """The design world's would-be automatic postings with the answer key, loaded once per process."""
    from cpgos.finance import cashapp as _ca
    with psycopg.connect(config.get("CPGOS_DATABASE_URL")) as c:
        c.execute("SET TRANSACTION READ ONLY")
        truth = dict(c.execute("SELECT remittance_line_id, invoice_id FROM eval.gt_remittance_alloc").fetchall())
        return stp_mod.items_from(_ca.match_all(c, "full", replay=True), truth, CASH_ENGINE)


@app.get("/api/stp/replay")
def stp_replay(fault: float = Query(0.2, ge=0, le=0.5), audit: float = Query(0.2, ge=0.01, le=1),
               seed: int = Query(1, ge=0, le=999)) -> dict:
    """A simulation on the design world (the answer key plays the reviewer), for the Today replay."""
    items = _stp_items(config.get("CPGOS_DATABASE_URL") or "")
    if not items:
        raise HTTPException(404, "no cash lines to replay: build the world first")
    return stp_mod.replay(items, fault, audit, seed)


# ---------- Lost sales (published by scripts/anomaly.py; read-only here) ----------

_LOST = Path(__file__).resolve().parents[2] / "data" / "processed" / "forecast" / "lost_sales.npz"


@_lru(maxsize=2)
def _lost(mtime: float):
    z = _np.load(_LOST, allow_pickle=False)
    return {k: z[k] for k in z.files}


def _lost_or_404():
    if not _LOST.exists():
        raise HTTPException(404, "no lost-sales flags published yet: run python scripts/anomaly.py publish")
    return _lost(_LOST.stat().st_mtime)


@app.get("/api/lost/summary")
def lost_summary() -> dict:
    """Estimated lost sales by store and week (a heat grid), by department, and the items losing most."""
    d = _lost_or_404()
    stores, weeks = sorted({str(s) for s in d["store"]}), sorted({str(w) for w in d["week"]})
    si, wi = {s: i for i, s in enumerate(stores)}, {w: i for i, w in enumerate(weeks)}
    grid = _np.zeros((len(stores), len(weeks)))
    for s, w, v in zip(d["store"], d["week"], d["lost"]):
        grid[si[str(s)], wi[str(w)]] += float(v)
    by_item: dict = {}
    for it, s, v in zip(d["item"], d["store"], d["lost"]):
        k = (str(it), str(s))
        by_item[k] = by_item.get(k, 0.0) + float(v)
    top = sorted(by_item.items(), key=lambda kv: -kv[1])[:30]
    counts: dict = {}
    for it, s in zip(d["item"], d["store"]):
        counts[(str(it), str(s))] = counts.get((str(it), str(s)), 0) + 1
    depts: dict = {}
    for dp, v in zip(d["dept"], d["lost"]):
        depts[str(dp)] = depts.get(str(dp), 0.0) + float(v)
    test = json.loads((_REPORTS / "anomaly-1.0.0_test.json").read_text()) if (_REPORTS / "anomaly-1.0.0_test.json").exists() else None
    return {"detector": str(d["detector"]), "flagged_weeks": int(len(d["lost"])), "lost": round(float(d["lost"].sum()), 2),
            "sold_total": float(d["sold_total"]) if "sold_total" in d else None,
            "stores": stores, "weeks": weeks, "grid": [[round(x, 2) for x in row] for row in grid],
            "by_dept": {k: round(v, 2) for k, v in sorted(depts.items(), key=lambda kv: -kv[1])},
            "top": [{"item": k[0], "store": k[1], "lost": round(v, 2), "weeks": counts[k]} for k, v in top],
            "test": None if not test else {"caught": test["detectors"][test["chosen"]]["caught"],
                                            "caught_dollars": test["detectors"][test["chosen"]]["caught_dollar_weighted"],
                                            "flag_rate": test["detectors"][test["chosen"]]["flag_rate_on_real_weeks"],
                                            "by_speed": test["detectors"][test["chosen"]]["by_speed"], "weeks": test["weeks"]}}


@app.get("/api/lost/cell")
def lost_cell(store: str = Query(..., max_length=8), week: str = Query(..., max_length=10)) -> list[dict]:
    """The flagged items behind one heat-grid cell, biggest loss first."""
    d = _lost_or_404()
    m = (d["store"] == store) & (d["week"] == week)
    rows = [{"item": str(i), "sold": float(s), "expected": round(float(e), 1), "price": round(float(p), 2),
             "lost": round(float(l), 2), "surprise": round(float(z), 1)}
            for i, s, e, p, l, z in zip(d["item"][m], d["sold"][m], d["expected"][m], d["price"][m], d["lost"][m], d["surprise"][m])]
    return sorted(rows, key=lambda r: -r["lost"])[:40]


@app.get("/api/lost/item")
def lost_item(item: str = Query(..., max_length=40), store: str = Query(..., max_length=8)) -> list[dict]:
    d = _lost_or_404()
    m = (d["item"] == item) & (d["store"] == store)
    return [{"week": str(w), "sold": float(s), "expected": round(float(e), 1), "lost": round(float(l), 2)}
            for w, s, e, l in sorted(zip(d["week"][m], d["sold"][m], d["expected"][m], d["lost"][m]))]


@app.get("/api/evaluation/agent-seeds")
def agent_seeds_summary(conn: psycopg.Connection = Depends(get_conn)) -> dict | None:
    """The headline agent comparison (Today and Investigate: "1 wrongful dispute against 24") with its population,
    without the per-claim list the stored report also keeps (about 600 KB). The Proof page showed only the
    one-ledger report, so the headline could not be checked there (tester report, issue #50)."""
    r = conn.execute("SELECT report_id, created_at, body - 'claims' AS body FROM eval.report "
                     "WHERE kind = 'agent_seeds' ORDER BY report_id DESC LIMIT 1").fetchone()
    if r is None:
        return None
    b = r["body"]
    return {"report_id": r["report_id"], "created_at": r["created_at"], "agent": b["agent"], "worlds": b["worlds"],
            "all_regions": b["all_regions"]}

# ---------- Releases: each model or prompt version's scores across releases (docs/decisions.md 135) ----------
# Release numbers follow dbt's mart_eval_releases rule (within a kind, ordered by created_at then report_id;
# tests/test_dbt.py checks the two agree). Only fields picked here reach the page: report bodies carry raw
# model and provider ids, and the page names models generically.

def _rate(d: dict | None) -> dict | None:
    return {"value": d["rate"], "k": d["k"], "n": d["n"], "ci95": d.get("ci95")} if isinstance(d, dict) and "rate" in d else None


def _generic(label: str) -> str:
    """Model names as the page shows them: a local model, a fine-tuned small model."""
    import re as _re
    label = _re.sub(r"LoRA \S+", "fine-tuned small local model", label)
    label = _re.sub(r"(?i)\b(qwen|llama|mistral|llava)[\w.:/-]*", "local model", label)
    return label.replace("NB", "n-gram classifier")


_TRACKS = [
    ("codes", "Reason-code reader", "Macro F1 on held-out wordings (higher is better)", True,
     lambda b: ({"value": (b.get("heldout") or {}).get("macro_f1"), "n": (b.get("heldout") or {}).get("n")},
                _generic(b.get("reader") or "") + f" · data {str(b.get('data', '')).removeprefix('reasons-')}")),
    ("routing_holdout", "Invoice reading policy", "Accepted fields that were right (higher is better)", True,
     lambda b: (_rate((b.get("two_readers_only") or {}).get("accepted_correct")), b.get("policy") or "")),
    ("cord_receipts_validation", "Receipt reader", "Receipts read exactly, every field (higher is better)", True,
     lambda b: (_rate((b.get("local_model") or {}).get("fully_exact")), "")),
    ("phase2a", "Deduction engine", "Valid claims wrongly disputed (lower is better)", False,
     lambda b: (_rate((b.get("deductions") or {}).get("false_dispute")), "")),
]


@app.get("/api/releases")
def releases(conn: psycopg.Connection = Depends(get_conn)) -> dict:
    tracks = []
    for kind, title, metric, higher, pick in _TRACKS:
        rows = conn.execute(
            """SELECT report_id, code_version, created_at,
                      row_number() OVER (ORDER BY created_at, report_id) AS release_number, body
               FROM eval.report WHERE kind = %s ORDER BY created_at, report_id""", (kind,)).fetchall()
        rel = []
        for r in rows:
            m, label = pick(r["body"])
            if not m or m.get("value") is None:
                continue
            rel.append({"release": r["release_number"], "report_id": r["report_id"], "date": r["created_at"].date().isoformat(),
                        "label": label or f"build {r['code_version']}", **m})
        if rel:
            tracks.append({"kind": kind, "title": title, "metric": metric, "higher_is_better": higher, "releases": rel})
    letters = conn.execute(
        """SELECT prompt_version, count(*) AS drafts,
                  count(*) FILTER (WHERE jsonb_array_length(payload->'unsupported') = 0) AS passed,
                  min(created_at)::date AS first_seen
           FROM audit_event WHERE action = 'letter_draft' AND prompt_version IS NOT NULL
           GROUP BY prompt_version ORDER BY prompt_version""").fetchall()
    judge = json.loads((_REPORTS / "judge-1.0.0.json").read_text()) if (_REPORTS / "judge-1.0.0.json").exists() else None
    by_version = ((judge or {}).get("summary", {}).get("letter", {}) or {}).get("by_prompt_version", {})
    tracks.append({"kind": "letters", "title": "Letter drafting prompt", "higher_is_better": True,
                   "metric": "Drafts whose every number traces to the facts (higher is better)",
                   "releases": [{"release": i + 1, "label": r["prompt_version"].removeprefix("letter-prompt-"),
                                 "date": r["first_seen"].isoformat(), "value": round(r["passed"] / r["drafts"], 4),
                                 "k": r["passed"], "n": r["drafts"],
                                 "judge_groundedness": (by_version.get(r["prompt_version"]) or {}).get("mean_groundedness"),
                                 "judge_n": (by_version.get(r["prompt_version"]) or {}).get("n")}
                                for i, r in enumerate(letters)]})
    return {"tracks": tracks, "judge": _judge_summary(judge)}


def _judge_summary(judge: dict | None) -> dict | None:
    """The outside-judge comparison, without the quoted texts' internal recording keys."""
    if judge is None:
        return None
    # The comparison was frozen and scored under letter-1.6.0; decision 136 (letter-1.7.0) added a separate
    # labelled-amount check after it, and nothing was re-scored (decision 135).
    out = {"version": judge["version"], "flag_below": judge["flag_below"], "kinds": {},
           "checker": "Compared against the number checker as of letter-1.6.0; 1.7.0 also checks labelled amounts."}
    for kind, k in judge["summary"].items():
        out["kinds"][kind] = {v: {f: k[v][f] for f in ("n", "ours_flagged", "ours_rate", "ours_ci95", "judge_scored",
                                                       "judge_missing", "judge_flagged", "judge_rate", "judge_ci95",
                                                       "mean_groundedness", "planted_outcome", "judge_any_sentence_rate",
                                                       "judge_any_sentence_n") if f in k[v]}
                              for v in ("original", "numeric_plant", "nonnumeric_plant")}
        out["kinds"][kind]["agreement"] = k["originals_agreement"]
        out["kinds"][kind]["relevance"] = k["relevance"]
        out["kinds"][kind]["disagreements"] = [{"text": d["text"], "ours_unsupported": d["ours_unsupported"],
                                                "groundedness": d["groundedness"]} for d in k["originals_disagreements"][:6]]
    return out
