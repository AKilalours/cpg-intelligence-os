-- Approved cash can never take an invoice past its total. Proposed matches can (the matcher holds those for a
-- person), which is why fct_invoice_payments counts only approved cash as collected and flags the rest.
select invoice_id, invoice_number, total_amount, matched_cash
from {{ ref('fct_invoice_payments') }}
where matched_cash > total_amount
