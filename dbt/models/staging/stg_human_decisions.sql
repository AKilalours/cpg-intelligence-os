-- A person's decision on a case (cpgos/agent/cases.py decide()). Cash and drift decisions carry no case.
select audit_event_id, case_id, actor_id as reviewer, action as human_action, created_at
from {{ source('ledger', 'audit_event') }}
where actor_type = 'human' and case_id is not null
