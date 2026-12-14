-- Durable, idempotent agent runs (docs/decisions.md 143).
-- A run is a list of claims; each claim is one step. A step's work (the agent's reads, its calculation rows, the
-- case, the audit event) and its row here commit in one transaction, so a step is either fully done or not at all.
-- The idempotency key is unique: a second process attempting the same step waits on the first, then is refused.
CREATE TABLE agent_run (
    run_id        BIGSERIAL PRIMARY KEY,
    run_key       TEXT NOT NULL UNIQUE,                  -- what the caller calls this run; the same key resumes it
    agent_version TEXT NOT NULL,
    params        JSONB NOT NULL,                        -- the claims, in order
    status        TEXT NOT NULL DEFAULT 'running' CHECK (status IN ('running', 'finished')),
    started_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    finished_at   TIMESTAMPTZ
);

CREATE TABLE agent_step (
    step_id         BIGSERIAL PRIMARY KEY,
    run_id          BIGINT NOT NULL REFERENCES agent_run(run_id),
    step_no         INTEGER NOT NULL,
    deduction_id    BIGINT NOT NULL REFERENCES deduction(deduction_id),
    idempotency_key TEXT NOT NULL UNIQUE,                -- sha256(run key, agent version, claim)
    case_id         BIGINT REFERENCES investigation_case(case_id),
    result          JSONB,                               -- the finding, so a resumed run can report every step
    started_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    finished_at     TIMESTAMPTZ,
    UNIQUE (run_id, step_no)
);
CREATE INDEX agent_step_case ON agent_step (case_id);

GRANT SELECT ON agent_run, agent_step TO cpgos_agent;
