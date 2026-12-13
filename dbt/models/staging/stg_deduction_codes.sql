select deduction_code_id, partner_id, code, description, code_family
from {{ source('ledger', 'deduction_code') }}
