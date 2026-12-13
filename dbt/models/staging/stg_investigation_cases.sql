select case_id, case_type, deduction_id, status as case_status, opened_at
from {{ source('ledger', 'investigation_case') }}
