-- One row per store the brand ships to: how much was billed, how fast and how fully it was paid, and how much was
-- taken back in invoice claims (shortages and late fees, the claims that carry their store). Each measure is also
-- ranked across stores, worst first, and the store is put in a quartile on claims per $1,000 billed.
-- Promotion and spoils claims are left out: their store is not granted to analytics (migration 0025).
with by_store as (
    select store_id, store_code, state,
           count(*) as invoices,
           sum(total_amount) as invoiced_amount,
           sum(matched_cash) as matched_cash,
           sum(cash_awaiting_review) as cash_awaiting_review,
           sum(invoice_claims) as invoice_claims,
           sum(invoice_claimed_amount) as invoice_claimed_amount,
           sum(invoice_claims_challenged_amount) as invoice_claims_challenged_amount,
           avg(days_to_first_payment) as avg_days_to_pay,
           percentile_cont(0.5) within group (order by days_to_first_payment) as median_days_to_pay,
           percentile_cont(0.9) within group (order by days_to_first_payment) as p90_days_to_pay,
           avg(paid_after_due_date::int) as share_paid_after_due_date,
           avg(no_cash_matched::int) as share_with_no_cash_matched,
           count(*) filter (where proposal_would_over_apply) as proposals_that_would_over_apply
    from {{ ref('fct_invoice_payments') }}
    where store_id is not null
    group by store_id, store_code, state
), rated as (
    select *,
           1000 * invoice_claimed_amount / nullif(invoiced_amount, 0) as claims_per_1000_billed,
           matched_cash / nullif(invoiced_amount, 0) as cash_collected_share,
           invoice_claims_challenged_amount / nullif(invoice_claimed_amount, 0) as challenged_share_of_claims
    from by_store
)
select *,
       rank() over (order by claims_per_1000_billed desc) as rank_claims_per_1000,
       rank() over (order by p90_days_to_pay desc) as rank_slowest_p90_payment,
       rank() over (order by cash_collected_share) as rank_lowest_collection,
       ntile(4) over (order by claims_per_1000_billed desc) as claims_quartile,
       claims_per_1000_billed - avg(claims_per_1000_billed) over () as claims_per_1000_vs_all_stores,
       claims_per_1000_billed - avg(claims_per_1000_billed) over (partition by state) as claims_per_1000_vs_state
from rated
