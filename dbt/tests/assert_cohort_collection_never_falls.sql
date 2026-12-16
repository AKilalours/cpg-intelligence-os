-- Within a cohort, money collected by day 30 <= day 45 <= day 60 <= day 90 <= to date. A fall means a bad filter.
select invoice_month from {{ ref('mart_payment_cohorts') }}
where collected_by_day_30 > collected_by_day_45 or collected_by_day_45 > collected_by_day_60
   or collected_by_day_60 > collected_by_day_90 or collected_by_day_90 > collected_to_date
