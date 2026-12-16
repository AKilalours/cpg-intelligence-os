-- One row per invoice: what was billed, the cash applied to it, when that cash arrived, cash still waiting for a
-- person's review, and the invoice claims taken against it. The base for payment timing and store scorecards.
-- Only approved cash counts as collected: a proposed match can be wrong (the matcher proposes, at confidence 0.5,
-- cash whose reference names an invoice that is already paid), so it is shown apart, never added in.
with cash as (
    select ca.invoice_id, ca.application_status, p.payment_date, ca.applied_amount
    from {{ ref('stg_cash_applications') }} ca
    join {{ ref('stg_remittance_lines') }} r using (remittance_line_id)
    join {{ ref('stg_payments') }} p using (payment_id)
    where ca.application_status in ('approved', 'proposed')
), cash_by_invoice as (
    select invoice_id,
           min(payment_date) filter (where application_status = 'approved') as first_payment_date,
           max(payment_date) filter (where application_status = 'approved') as last_payment_date,
           coalesce(sum(applied_amount) filter (where application_status = 'approved'), 0) as matched_cash,
           coalesce(sum(applied_amount) filter (where application_status = 'proposed'), 0) as cash_awaiting_review
    from cash
    group by invoice_id
), claim_links as (
    -- The resolved link when there is one, otherwise the invoice number the retailer wrote, matched exactly within
    -- the same partner. A reference that matches no invoice stays unlinked rather than guessed.
    select f.deduction_id, f.amount, f.engine_verdict, coalesce(d.invoice_id, i.invoice_id) as invoice_id
    from {{ ref('fct_deductions') }} f
    join {{ ref('stg_deductions') }} d using (deduction_id)
    left join {{ ref('stg_invoices') }} i on i.invoice_number = d.raw_invoice_ref and i.partner_id = d.partner_id
), claims as (
    select invoice_id, count(*) as invoice_claims, sum(amount) as invoice_claimed_amount,
           sum(amount) filter (where engine_verdict in ('invalid', 'partially_valid')) as invoice_claims_challenged_amount
    from claim_links
    where invoice_id is not null
    group by invoice_id
)
select i.invoice_id, i.invoice_number, i.partner_id, s.store_id, s.store_code, s.state,
       i.invoice_date, i.due_date, date_trunc('month', i.invoice_date)::date as invoice_month,
       i.total_amount,
       coalesce(c.matched_cash, 0) as matched_cash,
       i.total_amount - coalesce(c.matched_cash, 0) as unmatched_amount,
       c.first_payment_date, c.last_payment_date,
       c.first_payment_date - i.invoice_date as days_to_first_payment,
       c.first_payment_date - i.due_date as days_past_due,
       coalesce(c.first_payment_date > i.due_date, false) as paid_after_due_date,
       c.first_payment_date is null as no_cash_matched,
       coalesce(c.cash_awaiting_review, 0) as cash_awaiting_review,
       -- A proposed match that would take the invoice past its total: approving it would pay the invoice twice.
       coalesce(c.matched_cash, 0) + coalesce(c.cash_awaiting_review, 0) > i.total_amount
           and coalesce(c.cash_awaiting_review, 0) > 0 as proposal_would_over_apply,
       coalesce(cl.invoice_claims, 0) as invoice_claims,
       coalesce(cl.invoice_claimed_amount, 0) as invoice_claimed_amount,
       coalesce(cl.invoice_claims_challenged_amount, 0) as invoice_claims_challenged_amount
from {{ ref('stg_invoices') }} i
left join {{ ref('stg_invoice_stores') }} s using (invoice_id)
left join cash_by_invoice c using (invoice_id)
left join claims cl using (invoice_id)
