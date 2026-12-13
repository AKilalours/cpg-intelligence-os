-- Claims, dollars and recoverable dollars by code family and the engine's latest verdict.
select code_family, engine_verdict, count(*) as claims, sum(amount) as claimed_amount,
       sum(recoverable_amount) as recoverable_amount
from {{ ref('fct_deductions') }}
group by code_family, engine_verdict
