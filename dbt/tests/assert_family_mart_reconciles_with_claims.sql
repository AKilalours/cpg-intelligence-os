-- The family mart must neither drop nor double-count a claim: claims and dollars add up exactly.
with m as (select sum(claims) as claims, sum(claimed_amount) as amount from {{ ref('mart_deductions_by_family') }}),
     s as (select count(*) as claims, coalesce(sum(amount), 0) as amount from {{ ref('stg_deductions') }})
select m.claims, s.claims as staged_claims, m.amount, s.amount as staged_amount
from m, s
where coalesce(m.claims, 0) <> s.claims or coalesce(m.amount, 0) <> s.amount
