"""API response models.

Money is typed as Decimal and serialized as a JSON string ("1234.50"), never
a float, so the browser receives exactly what the ledger holds.
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

from pydantic import BaseModel


class Health(BaseModel):
    database: str
    migrations_applied: list[str]


class Exposure(BaseModel):
    as_of: date                     # the financial world's clock; today when no world is loaded
    open_deductions: int
    open_deduction_amount: Decimal
    deductions_due_soon: int        # dispute deadline within DUE_SOON_DAYS (app.py); was a separate 14-day window
    due_soon_days: int = 21
    unapplied_cash: Decimal
    proposed_cash_applications: int


class DataCoverage(BaseModel):
    dataset_versions: int
    real_dataset_versions: int
    sales_observations: int
    skus: int
    stores: int
    source_documents: int
    quarantined_rows: int


class IngestionRun(BaseModel):
    run_id: int
    dataset_key: str
    file_name: str
    data_origin: str
    contract_name: str
    contract_version: str
    code_version: str
    status: str
    rows_in: int | None
    rows_loaded: int | None
    rows_quarantined: int | None
    failure_reason: str | None
    scope: dict
    started_at: datetime
    finished_at: datetime | None


class Overview(BaseModel):
    exposure: Exposure
    coverage: DataCoverage
    recent_runs: list[IngestionRun]


class DatasetStatus(BaseModel):
    key: str
    title: str
    origin: str
    method: str
    license: str
    license_verified: bool
    license_accepted: bool
    files_present: bool
    versions_loaded: int
    landing_page: str


class Deduction(BaseModel):
    deduction_id: int
    claim_number: str
    partner: str
    code: str | None
    code_family: str | None
    amount: Decimal
    deduction_date: date
    dispute_deadline: date | None
    days_to_deadline: int | None
    status: str
    store: str | None = None
    raw_reason: str | None = None
    verdict: str | None = None
    rule: str | None = None
    supported_amount: Decimal | None = None
    recoverable_amount: Decimal | None = None
    priority_rank: int | None = None


class DeductionDetail(Deduction):
    engine_version: str | None
    evidence: dict | None
    calculation_id: int | None
    assessed_at: datetime | None


class SalesPoint(BaseModel):
    obs_date: date
    units: Decimal
    shelf_price: Decimal | None
    promo_flag: bool | None
    promo_flag_source: str | None


class SalesSeries(BaseModel):
    sku_code: str
    store: str
    granularity: str
    data_origin: str
    points: list[SalesPoint]


class SeriesKey(BaseModel):
    sku_code: str
    store: str
    granularity: str
    category: str | None
    observations: int
    total_units: Decimal


class CashAppItem(BaseModel):
    remittance_line_id: int
    payment_reference: str
    payment_date: date
    raw_invoice_ref: str | None
    amount: Decimal
    suggested_invoice: str | None
    confidence: Decimal | None
    explanation: dict | None
    invoice_amount: Decimal | None = None        # the suggested invoice, side by side with the payment
    invoice_date: date | None = None


class CashAppSummary(BaseModel):
    cash_lines: int
    auto_applied: int
    approved_by_person: int = 0
    rejected_by_person: int = 0
    in_review: int
    unmatched: int
    applied_amount: Decimal
    unapplied_cash: Decimal
    # Unposted cash = cash lines not yet posted (most of them waiting for review) minus what retailers deducted
    # on their remittances. Today shows the first; this page showed only the total (tester report, issue #50).
    not_posted_amount: Decimal = Decimal(0)
    deducted_on_remittances: Decimal = Decimal(0)
    review_queue: list[CashAppItem]
    unmatched_lines: list[CashAppItem]


class EvaluationReport(BaseModel):
    report_id: int
    kind: str
    code_version: str
    created_at: datetime
    body: dict


# ---------- the phase 2a report's deduction section, declared (an undeclared shape broke the web page) ----------

class RateOut(BaseModel):
    k: int
    n: int
    rate: float | None
    ci95: list[float] | tuple[float, float] | None


class DeductionScore(BaseModel):
    deductions: int
    needs_evidence: RateOut
    recoverable_exact_to_the_cent_when_decided: RateOut
    false_approval: RateOut
    false_dispute: RateOut
    true_recoverable_total: str
    found_recoverable_total: str


class RegionScore(DeductionScore):
    regions: list[str]


class Phase2aDeductions(DeductionScore):
    design_region: RegionScore
    report_region: RegionScore
    mistakes: list[dict]
    by_reason: dict[str, dict]


class FlowStream(BaseModel):
    key: str
    amount: Decimal
    count: int
    recoverable: Decimal | None = None


class MoneyFlow(BaseModel):
    """Where the retailers' money went, to the cent. Every stream is disjoint, so they add up."""
    as_of: date | None
    cash: list[FlowStream]
    deductions: list[FlowStream]
