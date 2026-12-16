-- The aging mart has one row per claim, and its work queue numbers every claim that can still be disputed 1..n.
select 'rows' as problem from {{ ref('mart_deduction_aging') }}
having count(*) <> (select count(*) from {{ ref('fct_deductions') }})
union all
select 'queue' from {{ ref('mart_deduction_aging') }}
where disputable_now
having count(*) <> coalesce(max(queue_position), 0) or count(distinct queue_position) <> count(*)
