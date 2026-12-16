-- The weekly marts are grids: one row per week and code family, and one per week, state and category.
select week_start, code_family as series from {{ ref('mart_deduction_weekly_anomalies') }}
group by 1, 2 having count(*) > 1
union all
select week_start, state || '/' || category from {{ ref('mart_sales_weekly_trends') }}
group by 1, 2 having count(*) > 1
