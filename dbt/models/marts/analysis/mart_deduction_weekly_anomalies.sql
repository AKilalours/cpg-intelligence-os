-- Claimed dollars per week and code family, empty weeks filled with zero, a 4-week average, and an anomaly score
-- against the 13 weeks before. The week itself is left out of its own baseline, so a spike cannot hide itself.
-- A score needs 13 full baseline weeks and some variation in them; otherwise it is null, never a guess.
with fct as (
    select date_trunc('week', deduction_date)::date as week_start, code_family, amount, recoverable_amount
    from {{ ref('fct_deductions') }}
), weeks as (
    select generate_series(min(week_start), max(week_start), interval '7 days')::date as week_start from fct
), families as (
    select distinct code_family from fct
), actual as (
    select week_start, code_family, count(*) as claims, sum(amount) as claimed_amount,
           sum(recoverable_amount) as recoverable_amount
    from fct
    group by week_start, code_family
), grid as (
    select w.week_start, f.code_family, coalesce(a.claims, 0) as claims,
           coalesce(a.claimed_amount, 0) as claimed_amount, coalesce(a.recoverable_amount, 0) as recoverable_amount
    from weeks w
    cross join families f
    left join actual a on a.week_start = w.week_start and a.code_family = f.code_family
), scored as (
    select *,
           avg(claimed_amount) over last4 as claimed_4wk_avg,
           avg(claimed_amount) over base13 as baseline_mean,
           stddev_samp(claimed_amount) over base13 as baseline_sd,
           count(*) over base13 as baseline_weeks,
           lag(claimed_amount) over (partition by code_family order by week_start) as prior_week_amount,
           sum(claimed_amount) over (partition by code_family order by week_start
                                     rows between unbounded preceding and current row) as claimed_to_date
    from grid
    window last4 as (partition by code_family order by week_start rows between 3 preceding and current row),
           base13 as (partition by code_family order by week_start rows between 13 preceding and 1 preceding)
)
select week_start, code_family, claims, claimed_amount, recoverable_amount, claimed_4wk_avg, prior_week_amount,
       claimed_amount - prior_week_amount as change_vs_prior_week, claimed_to_date,
       baseline_weeks, baseline_mean, baseline_sd,
       case when baseline_weeks = 13 and baseline_sd > 0 then (claimed_amount - baseline_mean) / baseline_sd end as z_score,
       coalesce(baseline_weeks = 13 and baseline_sd > 0 and abs(claimed_amount - baseline_mean) >= 3 * baseline_sd,
                false) as is_anomaly
from scored
