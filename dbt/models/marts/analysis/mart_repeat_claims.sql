-- Claims that repeat an earlier claim exactly: same code, reason, item, invoice, period and amount. The amount is part
-- of the key because a claim's store is not granted to analytics, so ten stores' spoils claims for one quarter would
-- otherwise look like one claim made ten times. A repeat is a lead to check (a double-dip, or a genuine second claim),
-- not a verdict; engine_rule says what the rules engine decided. Items are also ranked by how often they are claimed
-- against, the "repeat offender" view.
with keyed as (
    select f.deduction_id, f.claim_number, f.code, f.code_family, f.amount, f.deduction_date,
           f.engine_verdict, f.engine_rule, f.recoverable_amount,
           d.raw_reason, d.sku_id, d.invoice_id, d.raw_invoice_ref, d.period_start, d.period_end,
           concat_ws('|', f.code, d.raw_reason, coalesce(d.invoice_id::text, d.raw_invoice_ref, '-'),
                     coalesce(d.sku_id::text, '-'), coalesce(d.period_start::text, '-'),
                     coalesce(d.period_end::text, '-'), f.amount::text) as claim_key
    from {{ ref('fct_deductions') }} f
    join {{ ref('stg_deductions') }} d using (deduction_id)
), ordered as (
    select *,
           count(*) over same_key as claims_with_same_key,
           row_number() over same_key_ordered as occurrence,
           first_value(claim_number) over same_key_ordered as first_claim_number,
           deduction_date - lag(deduction_date) over same_key_ordered as days_since_previous
    from keyed
    window same_key as (partition by claim_key),
           same_key_ordered as (partition by claim_key order by deduction_date, deduction_id)
)
select o.*,
       occurrence > 1 as is_repeat,
       sku_totals.claims as sku_claims,
       case when o.sku_id is not null then dense_rank() over (partition by (o.sku_id is null) order by sku_totals.claims desc)
       end as sku_claim_rank
from ordered o
left join (select sku_id, count(*) as claims from keyed where sku_id is not null group by sku_id) sku_totals
    using (sku_id)
