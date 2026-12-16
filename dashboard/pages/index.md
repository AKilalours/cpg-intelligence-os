---
title: Deductions and cash, at a glance
---

<small>Walmart (M5) through KeHE, 10 stores, as of 2016-05-22. Sales are real M5; the finance ledger is simulated on them.</small>

```sql kpis
select * from cpg.kpis
```

<BigValue data={kpis} value=claims title="Claims"/>
<BigValue data={kpis} value=claimed title="Claimed" fmt=usd0/>
<BigValue data={kpis} value=recoverable title="Recoverable" fmt=usd0/>
<BigValue data={kpis} value=invoiced title="Invoiced" fmt=usd0/>
<BigValue data={kpis} value=collected title="Collected (approved)" fmt=usd0/>

## Dispute windows

```sql windows
select case window_state
         when 'window_closed' then 'Window closed'
         when 'closing_within_21_days' then 'Closes within 21 days'
         when 'open' then 'Open'
         else 'No deadline' end as dispute_window, claims, claimed, recoverable
from cpg.aging_by_window
```

<BarChart data={windows} x=dispute_window y=recoverable yFmt=usd0 title="Recoverable dollars by dispute window" swapXY=true/>

```sql queue
select queue_position as place, claim_number as claim, code_family as family, amount, recoverable_amount as recoverable,
       dispute_deadline as deadline, days_left_to_dispute as days_left
from cpg.dispute_queue order by queue_position
```

<DataTable data={queue} rows=10 title="Still disputable, by deadline">
  <Column id=place title="#"/>
  <Column id=claim/>
  <Column id=family/>
  <Column id=amount fmt=usd2/>
  <Column id=recoverable fmt=usd2 contentType=colorscale/>
  <Column id=deadline/>
  <Column id=days_left/>
</DataTable>

## Cash held for review

```sql over
select invoice_number as invoice, store_code as store, invoice_date, total_amount as invoice_total,
       matched_cash as approved, cash_awaiting_review as proposed, would_pay_twice
from cpg.over_apply
```

<DataTable data={over} title="Proposed matches that would pay an invoice twice">
  <Column id=invoice/>
  <Column id=store/>
  <Column id=invoice_date/>
  <Column id=invoice_total fmt=usd2/>
  <Column id=approved fmt=usd2/>
  <Column id=proposed fmt=usd2/>
  <Column id=would_pay_twice fmt=usd2 contentType=colorscale/>
</DataTable>
