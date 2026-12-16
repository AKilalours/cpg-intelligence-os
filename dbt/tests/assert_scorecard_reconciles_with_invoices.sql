-- The store scorecard must neither drop nor double-count billing or invoice claims.
with s as (select sum(invoices) as invoices, sum(invoiced_amount) as billed, sum(invoice_claims) as claims
           from {{ ref('mart_store_scorecard') }}),
     f as (select count(*) as invoices, sum(total_amount) as billed, sum(invoice_claims) as claims
           from {{ ref('fct_invoice_payments') }} where store_id is not null)
select * from s, f
where s.invoices <> f.invoices or s.billed <> f.billed or s.claims <> f.claims
