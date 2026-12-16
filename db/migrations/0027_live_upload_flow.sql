-- The live upload-to-match flow (docs/decisions.md 145): a visitor uploads an invoice image, tier 1 (OCR + rules)
-- reads it, the cash-application engine looks for the payment that pays it, and the result is saved here.
--
-- Its own schema and its own role. The public endpoint runs every statement as cpgos_live, which can write
-- only live.* and read the two models it needs. Even a bug in the endpoint cannot touch the ledger, the
-- answer key or any decision table: Postgres refuses, not the code.
--
-- No image is stored, only its hash, size and what was read from it. Uploads expire after 7 days.

CREATE SCHEMA IF NOT EXISTS live;

CREATE TABLE live.upload (
    upload_id         BIGSERIAL PRIMARY KEY,
    token_sha256      CHAR(64) NOT NULL,                 -- the result's key is shown once; only its hash is kept
    image_sha256      CHAR(64) NOT NULL,
    mime_type         TEXT NOT NULL CHECK (mime_type IN ('image/png', 'image/jpeg')),
    byte_size         INTEGER NOT NULL CHECK (byte_size > 0),
    width             INTEGER NOT NULL CHECK (width > 0),
    height            INTEGER NOT NULL CHECK (height > 0),
    sample_key        TEXT,                              -- set when the image is one of the published samples
    layout_key        TEXT,                              -- NULL: a layout the router has not seen
    layout_distance   REAL,
    layout_model_id   BIGINT,
    rules_model_id    BIGINT NOT NULL,
    extractor_version TEXT NOT NULL,
    read_seconds      REAL NOT NULL,
    created_at        TIMESTAMPTZ NOT NULL DEFAULT now(),
    expires_at        TIMESTAMPTZ NOT NULL DEFAULT now() + INTERVAL '7 days'
);
CREATE INDEX ON live.upload (expires_at);

-- One row per field per source: what tier 1 read, and what a person typed over it.
CREATE TABLE live.field (
    upload_id   BIGINT NOT NULL REFERENCES live.upload ON DELETE CASCADE,
    field_name  TEXT NOT NULL,
    source      TEXT NOT NULL CHECK (source IN ('rules', 'person')),
    value       TEXT,
    raw_text    TEXT,
    bbox        JSONB,
    path        TEXT,
    signals     JSONB,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (upload_id, field_name, source)
);

-- Payment lines shaped like remittance_line, so the real engine reads them unchanged. 'sample' lines are the
-- published simulated remittance (cpgos/live_samples.json); 'visitor' lines belong to one upload only.
CREATE TABLE live.payment (
    payment_line_id BIGSERIAL PRIMARY KEY,
    source          TEXT NOT NULL CHECK (source IN ('sample', 'visitor')),
    sample_key      TEXT UNIQUE,
    upload_id       BIGINT REFERENCES live.upload ON DELETE CASCADE,
    payment_date    DATE NOT NULL,
    gross_amount    NUMERIC(14,2) NOT NULL CHECK (gross_amount > 0),
    deduction_amount NUMERIC(14,2) NOT NULL DEFAULT 0 CHECK (deduction_amount >= 0),
    net_amount      NUMERIC(14,2) NOT NULL CHECK (net_amount > 0),
    raw_invoice_ref TEXT,
    raw_code        TEXT,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    CHECK (net_amount = gross_amount - deduction_amount),
    CHECK ((source = 'sample') = (sample_key IS NOT NULL)),
    CHECK ((source = 'visitor') = (upload_id IS NOT NULL))
);

-- Every matching run is kept, newest last: a correction or an added payment adds a run, never rewrites one.
CREATE TABLE live.match_run (
    match_run_id    BIGSERIAL PRIMARY KEY,
    upload_id       BIGINT NOT NULL REFERENCES live.upload ON DELETE CASCADE,
    status          TEXT NOT NULL CHECK (status IN ('matched', 'review', 'unmatched', 'needs_fields')),
    engine_version  TEXT NOT NULL,
    invoice         JSONB NOT NULL,                     -- the values the engine was given
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE live.match (
    match_run_id    BIGINT NOT NULL REFERENCES live.match_run ON DELETE CASCADE,
    payment_line_id BIGINT NOT NULL REFERENCES live.payment ON DELETE CASCADE,
    decision        TEXT NOT NULL CHECK (decision IN ('auto', 'review')),
    method          TEXT NOT NULL,
    confidence      NUMERIC(5,4) NOT NULL CHECK (confidence BETWEEN 0 AND 1),
    applied_amount  NUMERIC(14,2) NOT NULL,
    explanation     JSONB NOT NULL,
    PRIMARY KEY (match_run_id, payment_line_id)
);

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'cpgos_live') THEN
        CREATE ROLE cpgos_live NOLOGIN;
    END IF;
    -- On a hosted Postgres the owner is not a superuser, and since Postgres 16 creating a role makes its creator
    -- a member with ADMIN but without SET, so SET ROLE cpgos_live fails there (tests/test_live.py reproduces it).
    -- Check the SET right itself: the MEMBER check is already true for the creator and would skip the grant.
    IF NOT (SELECT rolsuper FROM pg_roles WHERE rolname = current_user) THEN
        IF current_setting('server_version_num')::int >= 160000 THEN
            IF NOT pg_has_role(current_user, 'cpgos_live', 'SET') THEN
                EXECUTE format('GRANT cpgos_live TO %I WITH SET TRUE', current_user);
            END IF;
        ELSIF NOT pg_has_role(current_user, 'cpgos_live', 'MEMBER') THEN
            EXECUTE format('GRANT cpgos_live TO %I', current_user);
        END IF;
    END IF;
END
$$;

GRANT USAGE ON SCHEMA live TO cpgos_live;
GRANT SELECT, INSERT, DELETE ON ALL TABLES IN SCHEMA live TO cpgos_live;
GRANT USAGE ON ALL SEQUENCES IN SCHEMA live TO cpgos_live;
GRANT USAGE ON SCHEMA public TO cpgos_live;
GRANT SELECT ON rules_model, layout_model, layout_centroid TO cpgos_live;
