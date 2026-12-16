-- Real M5 weekly sales (dated by the first day of the Walmart week). Revenue is units times the week's shelf price;
-- a week with no shelf price (the item was not on sale yet) has no revenue rather than a made-up one.
select s.obs_date as week_start, s.sku_id, p.sku_code, p.category, p.department, s.store_id, st.external_code as store_code,
       st.region as state, s.units, s.shelf_price, s.units * s.shelf_price as revenue
from {{ source('ledger', 'sales_observation') }} s
join {{ source('ledger', 'product') }} p using (sku_id)
join {{ source('ledger', 'store') }} st using (store_id)
where s.granularity = 'week'
