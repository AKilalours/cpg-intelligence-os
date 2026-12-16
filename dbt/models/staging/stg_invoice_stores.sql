-- Which store each invoice shipped to. Invoice claims (shortages, late fees) inherit this store; a promotion or
-- spoils claim's store is not granted to analytics (migration 0025) and is never derived here.
select i.invoice_id, i.store_id, st.external_code as store_code, st.region as state
from {{ source('ledger', 'invoice') }} i
left join {{ source('ledger', 'store') }} st using (store_id)
