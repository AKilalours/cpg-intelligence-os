select invoice_id, invoice_number, partner_id, po_number, invoice_date, due_date, currency,
       total_amount, status as invoice_status
from {{ source('ledger', 'invoice') }}
