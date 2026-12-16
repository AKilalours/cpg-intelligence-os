---
title: Claims over time
---

```sql weekly
select week_start, code_family as family, claimed_amount from cpg.weekly_claims
```

<AreaChart data={weekly} x=week_start y=claimed_amount series=family yFmt=usd0 title="Claimed per week, by family"/>

```sql flagged
select week_start, code_family as family, claimed_amount, round(z_score, 1) as z_score
from cpg.weekly_claims where is_anomaly order by abs(z_score) desc
```

<DataTable data={flagged} rows=10 title="Weeks 3 or more standard deviations from the 13 weeks before">
  <Column id=week_start/>
  <Column id=family/>
  <Column id=claimed_amount fmt=usd2/>
  <Column id=z_score/>
</DataTable>

<small>Spoils are claimed once a quarter, so a quarter's claim always stands out against quiet weeks.</small>

```sql aging
select age_bucket, age_bucket_order, code_family as family, claimed from cpg.aging_by_bucket order by age_bucket_order
```

<BarChart data={aging} x=age_bucket y=claimed series=family yFmt=usd0 sort=false title="Claimed dollars by age"/>

```sql repeats
select claim_number as claim, first_claim_number as repeats_claim, code_family as family, amount, days_since_previous
from cpg.repeat_claims
```

<DataTable data={repeats} title="Repeat claims: same code, reason, invoice, item, period and amount">
  <Column id=claim/>
  <Column id=repeats_claim/>
  <Column id=family/>
  <Column id=amount fmt=usd2/>
  <Column id=days_since_previous/>
</DataTable>
