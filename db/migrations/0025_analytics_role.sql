-- dbt (docs/decisions.md 134) runs as its own role. It reads the ledger tables its models use and the
-- published scored reports, writes only into two schemas of its own, and gets nothing in the hidden
-- evidence overlay (schema "evidence") or the verified-label tables (eval.gt_*, document/receipt gold).
-- So a model that reached for a label, or tried to change a ledger row, fails on a permission error.
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'cpgos_analytics') THEN
        CREATE ROLE cpgos_analytics NOLOGIN;
    END IF;
END $$;

CREATE SCHEMA IF NOT EXISTS analytics_staging;
CREATE SCHEMA IF NOT EXISTS analytics_marts;
GRANT USAGE, CREATE ON SCHEMA analytics_staging, analytics_marts TO cpgos_analytics;

GRANT USAGE ON SCHEMA public TO cpgos_analytics;
GRANT SELECT ON trading_partner, invoice, payment, remittance_line, cash_application, deduction_code,
                deduction_assessment, investigation_case, audit_event, world_clock TO cpgos_analytics;
-- Every deduction column except the true store, as for the engine (0013): reporting has no need for it.
GRANT SELECT (deduction_id, claim_number, partner_id, remittance_line_id, deduction_code_id, raw_reason, amount,
              deduction_date, dispute_deadline, raw_invoice_ref, invoice_id, promotion_id, status,
              dataset_version_id, sku_id, claimed_units, period_start, period_end)
    ON deduction TO cpgos_analytics;

GRANT USAGE ON SCHEMA eval TO cpgos_analytics;
GRANT SELECT ON eval.report TO cpgos_analytics;
