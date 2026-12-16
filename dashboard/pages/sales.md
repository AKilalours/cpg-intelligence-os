---
title: Real sales
---

<small>Weekly Walmart M5 revenue (units times shelf price), 10 stores, last two full years.</small>

```sql weekly
select week_start, state, revenue from cpg.sales_weekly where category = 'FOODS'
```

<LineChart data={weekly} x=week_start y=revenue series=state yFmt=usd0 title="FOODS revenue per week, by state"/>

```sql snap
select state, snap_band, weeks, avg_weekly_revenue from cpg.snap_foods
```

<BarChart data={snap} x=state y=avg_weekly_revenue series=snap_band type=grouped yFmt=usd0 title="FOODS revenue per week, by SNAP days in the week (last 52 weeks)"/>

```sql backtest
select state, category, error_prior_4wk_avg, error_same_week_last_year, share_won_by_4wk_avg
from cpg.forecast_backtest
```

<DataTable data={backtest} title="One-week-ahead forecast error, last 52 weeks">
  <Column id=state/>
  <Column id=category/>
  <Column id=error_prior_4wk_avg title="Error: last 4 weeks' average" fmt=pct1 contentType=colorscale/>
  <Column id=error_same_week_last_year title="Error: same week last year" fmt=pct1/>
  <Column id=share_won_by_4wk_avg title="Weeks the 4-week average was closer" fmt=pct0/>
</DataTable>
