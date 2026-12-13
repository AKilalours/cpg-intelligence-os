select assessment_id, deduction_id, engine_version, verdict, rule, supported_amount,
       recoverable_amount, calculation_id, created_at
from {{ source('ledger', 'deduction_assessment') }}
