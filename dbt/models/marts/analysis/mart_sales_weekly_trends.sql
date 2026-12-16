-- Real M5 sales by state, category and Walmart week (6.7M item-store-week rows in), with a 4-week average,
-- growth on the same week a year earlier, an anomaly score against the 13 weeks before, and two simple forecasts
-- scored against what actually sold: the average of the previous 4 weeks, and the same week last year.
-- The latest week is left out: M5 ends two days into it, so it is not a full week.
with weekly as (
    select week_start, state, category, sum(units) as units, sum(revenue) as revenue, count(distinct sku_id) as items_sold
    from {{ ref('stg_sales_weeks') }}
    where week_start < (select max(week_start) from {{ ref('stg_sales_weeks') }})
    group by week_start, state, category
), windowed as (
    select *,
           avg(revenue) over last4 as revenue_4wk_avg,
           avg(revenue) over prior4 as forecast_prior_4wk_avg,
           count(*) over prior4 as prior_weeks,
           lag(revenue, 52) over series as revenue_52wk_ago,
           lag(week_start, 52) over series as week_52wk_ago,
           avg(revenue) over base13 as baseline_mean,
           stddev_samp(revenue) over base13 as baseline_sd,
           count(*) over base13 as baseline_weeks,
           revenue / sum(revenue) over (partition by week_start, state) as share_of_state_revenue
    from weekly
    window series as (partition by state, category order by week_start),
           last4 as (partition by state, category order by week_start rows between 3 preceding and current row),
           prior4 as (partition by state, category order by week_start rows between 4 preceding and 1 preceding),
           base13 as (partition by state, category order by week_start rows between 13 preceding and 1 preceding)
), checked as (
    -- A lag of 52 rows is "a year ago" only if no week is missing in between; otherwise it is left null.
    select *, case when week_52wk_ago = week_start - 364 then revenue_52wk_ago end as revenue_same_week_last_year
    from windowed
)
select week_start, state, category, units, revenue, items_sold, revenue_4wk_avg, share_of_state_revenue,
       revenue_same_week_last_year,
       revenue / nullif(revenue_same_week_last_year, 0) - 1 as growth_vs_last_year,
       baseline_weeks, baseline_mean, baseline_sd,
       case when baseline_weeks = 13 and baseline_sd > 0 then (revenue - baseline_mean) / baseline_sd end as z_score,
       coalesce(baseline_weeks = 13 and baseline_sd > 0 and abs(revenue - baseline_mean) >= 3 * baseline_sd, false)
           as is_anomaly,
       case when prior_weeks = 4 then forecast_prior_4wk_avg end as forecast_prior_4wk_avg,
       case when prior_weeks = 4 then abs(revenue - forecast_prior_4wk_avg) / nullif(revenue, 0) end as ape_prior_4wk_avg,
       revenue_same_week_last_year as forecast_same_week_last_year,
       abs(revenue - revenue_same_week_last_year) / nullif(revenue, 0) as ape_same_week_last_year
from checked
