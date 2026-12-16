-- An anomaly score is only given with a full 13-week baseline that ends the week before; never on a guess.
select week_start, code_family from {{ ref('mart_deduction_weekly_anomalies') }}
where (z_score is not null and baseline_weeks <> 13) or (is_anomaly and z_score is null)
union all
select week_start, state from {{ ref('mart_sales_weekly_trends') }}
where (z_score is not null and baseline_weeks <> 13) or (is_anomaly and z_score is null)
