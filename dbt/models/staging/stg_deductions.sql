-- Every column except the true store, which cpgos_analytics is not granted (migration 0025).
select deduction_id, claim_number, partner_id, remittance_line_id, deduction_code_id, raw_reason,
       amount, deduction_date, dispute_deadline, raw_invoice_ref, invoice_id, promotion_id, status as ledger_status,
       sku_id, claimed_units, period_start, period_end
from {{ source('ledger', 'deduction') }}
