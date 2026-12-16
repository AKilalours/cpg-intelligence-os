-- Every claim aged against the ledger's own clock: how old it is, how long is left to dispute it, and its place
-- in the queue of money that can still be recovered. "Closing soon" is 21 days, the app's own urgency window
-- (cpgos/finance/deductions.py URGENT_DAYS), so this queue and the review queue agree.
with today as (
    select coalesce(max(as_of_date), current_date) as as_of from {{ source('ledger', 'world_clock') }}
), aged as (
    select f.deduction_id, f.claim_number, f.code, f.code_family, f.amount, f.deduction_date, f.dispute_deadline,
           f.engine_verdict, f.engine_rule, f.recoverable_amount, t.as_of,
           t.as_of - f.deduction_date as age_days,
           f.dispute_deadline - t.as_of as days_left_to_dispute
    from {{ ref('fct_deductions') }} f
    cross join today t
), labelled as (
    select *,
           case when age_days <= 30 then '0-30' when age_days <= 60 then '31-60' when age_days <= 90 then '61-90'
                when age_days <= 180 then '91-180' else '181+' end as age_bucket,
           case when age_days <= 30 then 1 when age_days <= 60 then 2 when age_days <= 90 then 3
                when age_days <= 180 then 4 else 5 end as age_bucket_order,
           case when days_left_to_dispute is null then 'no_deadline'
                when days_left_to_dispute < 0 then 'window_closed'
                when days_left_to_dispute <= 21 then 'closing_within_21_days'
                else 'open' end as window_state,
           coalesce(recoverable_amount > 0 and days_left_to_dispute >= 0, false) as disputable_now
    from aged
)
select *,
       -- The work queue: claims that can still be disputed, soonest deadline first, then the most money.
       case when disputable_now then row_number() over queue end as queue_position,
       case when disputable_now then sum(recoverable_amount) over queue_running end as recoverable_running_total,
       -- Per code family: money already lost to the window next to money still recoverable.
       coalesce(sum(recoverable_amount) filter (where days_left_to_dispute < 0) over fam, 0) as family_recoverable_expired,
       coalesce(sum(recoverable_amount) filter (where disputable_now) over fam, 0) as family_recoverable_open,
       amount / nullif(sum(amount) over fam, 0) as share_of_family_claimed
from labelled
window queue as (partition by disputable_now order by dispute_deadline, recoverable_amount desc, deduction_id),
       queue_running as (partition by disputable_now order by dispute_deadline, recoverable_amount desc, deduction_id
                         rows between unbounded preceding and current row),
       fam as (partition by code_family)
