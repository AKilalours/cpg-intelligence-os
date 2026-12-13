-- Unapplied cash can never be negative. Caught a real modelling bug while building (decision 134): the
-- retailer's deduction lines (negative net, no gross) were labelled "unmatched", -$38,091 of "cash to match".
select remittance_line_id, net_amount, approved_amount, unapplied_amount, application_state
from {{ ref('fct_remittance_lines') }}
where unapplied_amount < 0
