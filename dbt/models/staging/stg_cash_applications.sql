select cash_application_id, remittance_line_id, invoice_id, applied_amount, method,
       confidence, status as application_status, created_at
from {{ source('ledger', 'cash_application') }}
