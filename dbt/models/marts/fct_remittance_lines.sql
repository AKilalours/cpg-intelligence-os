-- One row per remittance line: what has been applied to it, by status, and what is still unapplied.
-- A line the retailer used to take a deduction (a claim points at it) is the claim, not cash to apply.
with claim_lines as (
    select distinct remittance_line_id from {{ ref('stg_deductions') }} where remittance_line_id is not null
), apps as (
    select remittance_line_id,
           sum(applied_amount) filter (where application_status = 'approved') as approved_amount,
           sum(applied_amount) filter (where application_status = 'proposed') as proposed_amount,
           count(*) filter (where application_status in ('approved', 'proposed')) as open_or_approved_applications,
           string_agg(distinct method, ',' order by method) as methods
    from {{ ref('stg_cash_applications') }}
    group by remittance_line_id
)
select r.remittance_line_id, r.payment_id, p.partner_id, p.payment_date,
       r.gross_amount, r.deduction_amount, r.net_amount,
       coalesce(a.approved_amount, 0) as approved_amount,
       coalesce(a.proposed_amount, 0) as proposed_amount,
       case when cl.remittance_line_id is not null then 0
            else r.net_amount - coalesce(a.approved_amount, 0) end as unapplied_amount,
       coalesce(a.open_or_approved_applications, 0) as open_or_approved_applications,
       a.methods,
       case when cl.remittance_line_id is not null then 'deduction'
            when coalesce(a.open_or_approved_applications, 0) = 0 then 'unmatched'
            when coalesce(a.approved_amount, 0) > 0 then 'approved'
            else 'proposed' end as application_state
from {{ ref('stg_remittance_lines') }} r
join {{ ref('stg_payments') }} p using (payment_id)
left join apps a using (remittance_line_id)
left join claim_lines cl using (remittance_line_id)
