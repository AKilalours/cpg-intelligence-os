-- One row per claim. "Latest" follows the app's own rule (cpgos/agent/cases.py _LATEST): highest case_id
-- per claim, highest audit_event_id per case; for assessments, highest assessment_id per claim.
with assessment as (
    select distinct on (deduction_id) deduction_id, assessment_id, engine_version, verdict, rule, recoverable_amount
    from {{ ref('stg_deduction_assessments') }}
    order by deduction_id, assessment_id desc
), case_ as (
    select distinct on (deduction_id) deduction_id, case_id, case_status, opened_at
    from {{ ref('stg_investigation_cases') }}
    where case_type = 'deduction'
    order by deduction_id, case_id desc
), rec as (
    select distinct on (case_id) case_id, agent_version, agent_action
    from {{ ref('stg_agent_recommendations') }}
    order by case_id, audit_event_id desc
), human as (
    select distinct on (case_id) case_id, human_action, reviewer
    from {{ ref('stg_human_decisions') }}
    order by case_id, audit_event_id desc
), today as (
    select coalesce(max(as_of_date), current_date) as as_of from {{ source('ledger', 'world_clock') }}
)
select d.deduction_id, d.claim_number, d.partner_id, tp.partner_name, d.deduction_code_id, dc.code,
       coalesce(dc.code_family, 'uncoded') as code_family,
       d.amount, d.deduction_date, d.dispute_deadline, d.ledger_status,
       d.dispute_deadline >= today.as_of as window_open,
       assessment.assessment_id, assessment.engine_version,
       coalesce(assessment.verdict, 'not_assessed') as engine_verdict, assessment.rule as engine_rule,
       coalesce(assessment.recoverable_amount, 0) as recoverable_amount,
       case_.case_id, case_.case_status, rec.agent_version, rec.agent_action,
       human.human_action, human.reviewer
from {{ ref('stg_deductions') }} d
cross join today
join {{ ref('stg_trading_partners') }} tp using (partner_id)
left join {{ ref('stg_deduction_codes') }} dc using (deduction_code_id)
left join assessment using (deduction_id)
left join case_ using (deduction_id)
left join rec using (case_id)
left join human using (case_id)
