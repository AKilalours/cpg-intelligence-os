select remittance_line_id, payment_id, line_number, raw_invoice_ref, raw_code,
       gross_amount, deduction_amount, net_amount
from {{ source('ledger', 'remittance_line') }}
