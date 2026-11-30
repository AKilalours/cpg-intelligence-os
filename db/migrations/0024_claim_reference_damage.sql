-- Evidence retrieval (docs/decisions.md 125): decision 124 found that `raw_invoice_ref` is never
-- damaged, so the exact join that already finds an invoice by it was never actually tested against a
-- typo, a transposed digit, a missing prefix, or a blank reference -- the ordinary ways a real
-- reference goes wrong. Same overlay architecture as 0013: the damage is a photocopy (schema
-- "evidence"), the original `deduction.raw_invoice_ref` is never touched, and only `observed.deduction`
-- shows the damaged value, to the engine and the agent alike (as 0013 already does for everything
-- else they both read).

CREATE TABLE evidence.claim_ref_damage (
    deduction_id    BIGINT PRIMARY KEY REFERENCES deduction,
    damaged_ref     TEXT,                    -- NULL: a blank reference
    kind            TEXT NOT NULL            -- 'typo' | 'transposed_digits' | 'missing_prefix' | 'blank_ref'
);

CREATE OR REPLACE VIEW observed.deduction AS
SELECT d.deduction_id, d.claim_number, d.partner_id, d.remittance_line_id, d.deduction_code_id, d.raw_reason,
       d.amount, d.deduction_date, d.dispute_deadline,
       CASE WHEN rd.deduction_id IS NULL THEN d.raw_invoice_ref ELSE rd.damaged_ref END AS raw_invoice_ref,
       d.invoice_id, d.promotion_id, d.status,
       d.dataset_version_id, d.sku_id, d.claimed_units, d.period_start, d.period_end,
       CASE WHEN m.deduction_id IS NULL THEN d.store_id END AS store_id
FROM public.deduction d LEFT JOIN evidence.claim_store_missing m ON m.deduction_id = d.deduction_id
     LEFT JOIN evidence.claim_ref_damage rd ON rd.deduction_id = d.deduction_id;
