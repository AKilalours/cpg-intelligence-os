select payment_id, partner_id, payment_reference, payment_date, currency, amount as payment_amount
from {{ source('ledger', 'payment') }}
