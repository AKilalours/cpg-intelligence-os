---
title: Store scorecard
---

```sql stores
select store_code as store, state, invoiced_amount as invoiced, cash_collected_share as collected,
       invoice_claims as claims, claims_per_1000_billed, challenged_share_of_claims as challenged,
       rank_claims_per_1000 as rank, claims_quartile as quartile
from cpg.store_scorecard order by rank
```

<BarChart data={stores} x=store y=claims_per_1000_billed sort=false title="Invoice claims per $1,000 billed"/>

<DataTable data={stores}>
  <Column id=rank/>
  <Column id=store/>
  <Column id=state/>
  <Column id=invoiced fmt=usd0/>
  <Column id=collected fmt=pct1/>
  <Column id=claims/>
  <Column id=claims_per_1000_billed fmt=num2 contentType=colorscale/>
  <Column id=challenged fmt=pct0/>
  <Column id=quartile/>
</DataTable>

```sql cohorts
select invoice_month, collected_by_day_30, collected_by_day_45, collected_by_day_60, collected_to_date
from cpg.payment_cohorts
```

<LineChart data={cohorts} x=invoice_month y={['collected_by_day_30','collected_by_day_45','collected_by_day_60']} yFmt=pct0 title="Share of each billing month collected by day 30, 45 and 60"/>
