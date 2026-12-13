-- The agent's recommendation on a case, as cpgos/agent/cases.py reads it.
select audit_event_id, case_id, actor_id as agent_version, payload ->> 'action' as agent_action,
       payload ->> 'reason' as agent_reason, payload ->> 'request' as agent_request,
       payload ->> 'engine_verdict' as engine_verdict_seen, model_version, prompt_version, created_at
from {{ source('ledger', 'audit_event') }}
where action = 'recommendation' and actor_type = 'agent'
