-- Invoices grouped by the month they were billed (a cohort), and how much of each cohort's billing had approved cash
-- applied within 30, 45, 60 and 90 days, so slower or leakier months stand out. Days count from the invoice date;
-- terms are 30 days. A cohort too recent to have N days behind every invoice shows null for day N, not a low rate. Change versus the previous cohort uses lag(); running totals show the cumulative book.
with cash as (
    select ca.invoice_id, p.payment_date, ca.applied_amount
    from {{ ref('stg_cash_applications') }} ca
    join {{ ref('stg_remittance_lines') }} r using (remittance_line_id)
    join {{ ref('stg_payments') }} p using (payment_id)
    where ca.application_status = 'approved'
), timed as (
    select fi.invoice_month, fi.invoice_id, c.applied_amount, c.payment_date - fi.invoice_date as days_after_invoice
    from {{ ref('fct_invoice_payments') }} fi
    join cash c using (invoice_id)
), cohort_cash as (
    select invoice_month,
           sum(applied_amount) filter (where days_after_invoice <= 30) as cash_by_day_30,
           sum(applied_amount) filter (where days_after_invoice <= 45) as cash_by_day_45,
           sum(applied_amount) filter (where days_after_invoice <= 60) as cash_by_day_60,
           sum(applied_amount) filter (where days_after_invoice <= 90) as cash_by_day_90,
           sum(applied_amount) as cash_to_date
    from timed
    group by invoice_month
), cohort as (
    select invoice_month, count(*) as invoices, sum(total_amount) as invoiced_amount, max(invoice_date) as last_invoice_date,
           sum(invoice_claimed_amount) as invoice_claimed_amount, sum(cash_awaiting_review) as cash_awaiting_review,
           percentile_cont(0.5) within group (order by days_to_first_payment) as median_days_to_pay,
           avg(paid_after_due_date::int) as share_paid_after_due_date
    from {{ ref('fct_invoice_payments') }}
    group by invoice_month
), today as (
    select coalesce(max(as_of_date), current_date) as as_of from {{ source('ledger', 'world_clock') }}
), joined as (
    select c.*, t.as_of - c.last_invoice_date as days_observed,
           case when t.as_of - c.last_invoice_date >= 30 then coalesce(cc.cash_by_day_30, 0) / c.invoiced_amount end
               as collected_by_day_30,
           case when t.as_of - c.last_invoice_date >= 45 then coalesce(cc.cash_by_day_45, 0) / c.invoiced_amount end
               as collected_by_day_45,
           case when t.as_of - c.last_invoice_date >= 60 then coalesce(cc.cash_by_day_60, 0) / c.invoiced_amount end
               as collected_by_day_60,
           case when t.as_of - c.last_invoice_date >= 90 then coalesce(cc.cash_by_day_90, 0) / c.invoiced_amount end
               as collected_by_day_90,
           coalesce(cc.cash_to_date, 0) / c.invoiced_amount as collected_to_date,
           c.invoiced_amount - coalesce(cc.cash_to_date, 0) as not_collected_amount
    from cohort c
    cross join today t
    left join cohort_cash cc using (invoice_month)
)
select *,
       collected_by_day_45 - lag(collected_by_day_45) over by_month as collected_by_day_45_change,
       sum(invoiced_amount) over (order by invoice_month rows between unbounded preceding and current row) as invoiced_running_total,
       sum(not_collected_amount) over (order by invoice_month rows between unbounded preceding and current row)
           as not_collected_running_total
from joined
window by_month as (order by invoice_month)
