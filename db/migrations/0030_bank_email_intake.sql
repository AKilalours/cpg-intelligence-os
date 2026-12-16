-- Bank files and emailed remittance advice (docs/decisions.md, "Cash from the bank, remittance from email").
-- Cash and its explanation arrive apart and in any order: the bank reports the money, the payer emails what it
-- was for. Each waits here until its partner arrives; only a matched pair becomes a payment.

CREATE TABLE bank_credit (
    bank_credit_id      BIGSERIAL PRIMARY KEY,
    dataset_version_id  BIGINT NOT NULL REFERENCES dataset_version,
    bank_reference      TEXT NOT NULL UNIQUE,          -- the bank's own reference for this credit
    type_code           TEXT NOT NULL,                 -- BAI2 detail type, e.g. 165 ACH credit, 115 lockbox
    originator          TEXT NOT NULL,                 -- who sent the money, as the bank wrote it
    partner_id          BIGINT REFERENCES trading_partner,
    payment_reference   TEXT NOT NULL,                 -- the payer's reference, as the bank carried it
    value_date          DATE NOT NULL,
    currency            CHAR(3) NOT NULL,
    amount              NUMERIC(14,2) NOT NULL CHECK (amount > 0),
    status              TEXT NOT NULL DEFAULT 'waiting' CHECK (status IN ('waiting', 'applied', 'held')),
    hold_reason         TEXT,
    payment_id          BIGINT REFERENCES payment ON DELETE CASCADE
);

CREATE TABLE remittance_advice (
    remittance_advice_id BIGSERIAL PRIMARY KEY,
    sha256              CHAR(64) NOT NULL UNIQUE,      -- the email's exact bytes: one email is read once
    file_name           TEXT NOT NULL,
    sender              TEXT NOT NULL,
    partner_id          BIGINT REFERENCES trading_partner,
    payment_reference   TEXT,
    stated_total        NUMERIC(14,2),
    lines               JSONB NOT NULL DEFAULT '[]',
    status              TEXT NOT NULL CHECK (status IN ('waiting', 'applied', 'held')),
    hold_reasons        JSONB NOT NULL DEFAULT '[]',
    payment_id          BIGINT REFERENCES payment ON DELETE CASCADE,
    received_at         TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX bank_credit_waiting ON bank_credit (partner_id, payment_reference) WHERE status = 'waiting';
CREATE INDEX remittance_advice_waiting ON remittance_advice (partner_id, payment_reference) WHERE status = 'waiting';

GRANT SELECT ON bank_credit, remittance_advice TO cpgos_reviewer, cpgos_engine;
