-- ERP write-back through a transactional outbox (docs/decisions.md, "Writing approved cash back to the ERP").
--
-- A posted match is only half done until the brand's ERP (its system of record) shows the same payment
-- application. The ERP is another system: its commit is not ours. So the instruction to the ERP is written
-- by a trigger in the SAME transaction that approves or reverses the match. Either both exist or neither
-- does. A separate sender delivers each instruction later, under an idempotency key, and records the ERP's
-- document number. Nobody but the trigger can create an instruction; the sender can only mark one delivered.

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'cpgos_erp_sender') THEN
        CREATE ROLE cpgos_erp_sender NOLOGIN;
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'cpgos_erp_standin') THEN
        CREATE ROLE cpgos_erp_standin NOLOGIN;
    END IF;
END $$;

CREATE TABLE erp_outbox (
    outbox_id           BIGSERIAL PRIMARY KEY,
    cash_application_id BIGINT NOT NULL REFERENCES cash_application,
    kind                TEXT NOT NULL CHECK (kind IN ('apply', 'reverse')),
    idempotency_key     CHAR(64) NOT NULL UNIQUE,      -- sha256('cpgos-erp-1|kind|cash_application_id')
    payload             JSONB NOT NULL,                -- exactly what the ERP is asked to post
    status              TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'sent', 'conflict')),
    attempts            INT NOT NULL DEFAULT 0 CHECK (attempts >= 0),
    last_error          TEXT,
    erp_document_id     TEXT,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    sent_at             TIMESTAMPTZ,
    UNIQUE (cash_application_id, kind),                -- one apply and at most one reverse per match
    CHECK ((status = 'sent') = (erp_document_id IS NOT NULL AND sent_at IS NOT NULL))
);
CREATE INDEX erp_outbox_pending ON erp_outbox (outbox_id) WHERE status = 'pending';

REVOKE ALL ON erp_outbox FROM PUBLIC;
GRANT SELECT ON erp_outbox TO cpgos_erp_sender, cpgos_reviewer, cpgos_engine;
GRANT UPDATE (status, attempts, last_error, erp_document_id, sent_at) ON erp_outbox TO cpgos_erp_sender;
GRANT INSERT ON audit_event TO cpgos_erp_sender;
GRANT USAGE ON SEQUENCE audit_event_audit_event_id_seq TO cpgos_erp_sender;

CREATE FUNCTION erp_payload(ca cash_application, k TEXT) RETURNS JSONB
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public, pg_temp AS $$
    SELECT jsonb_build_object(
        'kind', k,
        'cash_application_id', ca.cash_application_id,
        'external_ref', 'cpgos-ca-' || ca.cash_application_id || CASE WHEN k = 'reverse' THEN '-rev' ELSE '' END,
        'reverses_external_ref', CASE WHEN k = 'reverse' THEN 'cpgos-ca-' || ca.cash_application_id END,
        'partner_id', i.partner_id,
        'invoice_number', i.invoice_number,
        'payment_reference', p.payment_reference,
        'payment_date', p.payment_date,
        'currency', p.currency,
        'amount', ca.applied_amount::text)
    FROM invoice i, remittance_line r JOIN payment p USING (payment_id)
    WHERE i.invoice_id = ca.invoice_id AND r.remittance_line_id = ca.remittance_line_id
$$;

CREATE FUNCTION erp_key(k TEXT, cash_application_id BIGINT) RETURNS CHAR(64)
LANGUAGE sql IMMUTABLE AS $$
    SELECT encode(sha256(convert_to('cpgos-erp-1|' || k || '|' || cash_application_id, 'UTF8')), 'hex')
$$;

CREATE FUNCTION erp_outbox_enqueue() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
DECLARE k TEXT;
BEGIN
    IF NEW.status = 'approved' AND (TG_OP = 'INSERT' OR OLD.status IS DISTINCT FROM 'approved') THEN
        k := 'apply';
    ELSIF TG_OP = 'UPDATE' AND NEW.status = 'reversed' AND OLD.status = 'approved' THEN
        k := 'reverse';
    ELSE
        RETURN NEW;
    END IF;
    INSERT INTO erp_outbox (cash_application_id, kind, idempotency_key, payload)
    VALUES (NEW.cash_application_id, k, erp_key(k, NEW.cash_application_id), erp_payload(NEW, k));
    RETURN NEW;
END $$;
REVOKE ALL ON FUNCTION erp_outbox_enqueue(), erp_payload(cash_application, TEXT) FROM PUBLIC;

CREATE TRIGGER cash_application_to_erp_outbox AFTER INSERT OR UPDATE OF status ON cash_application
    FOR EACH ROW EXECUTE FUNCTION erp_outbox_enqueue();

-- Matches posted before this migration: bring the ERP level once (apply, then reverse where reversed).
INSERT INTO erp_outbox (cash_application_id, kind, idempotency_key, payload)
SELECT c.cash_application_id, k.kind, erp_key(k.kind, c.cash_application_id), erp_payload(c, k.kind)
FROM cash_application c
CROSS JOIN LATERAL (VALUES ('apply'), ('reverse')) AS k(kind)
WHERE (k.kind = 'apply' AND c.status IN ('approved', 'reversed'))
   OR (k.kind = 'reverse' AND c.status = 'reversed')
ORDER BY c.cash_application_id, k.kind;

-- The stand-in ERP: another system's ledger, kept in its own schema and reached only through its own role and
-- its own connection (cpgos/erp/standin.py), never inside our transactions. Like many real ERPs it does NOT
-- refuse a second posting with the same external reference by itself: preventing duplicates is the sender's job.
CREATE SCHEMA erp_standin;
REVOKE ALL ON SCHEMA erp_standin FROM PUBLIC;
GRANT USAGE ON SCHEMA erp_standin TO cpgos_erp_standin;
CREATE SEQUENCE erp_standin.document_no;
CREATE TABLE erp_standin.journal_entry (
    document_id          TEXT PRIMARY KEY DEFAULT 'JE-' || lpad(nextval('erp_standin.document_no')::text, 7, '0'),
    external_ref         TEXT NOT NULL,                -- not unique, on purpose (see above)
    kind                 TEXT NOT NULL CHECK (kind IN ('apply', 'reverse')),
    reverses_document_id TEXT REFERENCES erp_standin.journal_entry,
    partner_id           BIGINT NOT NULL,
    invoice_number       TEXT NOT NULL,
    amount               NUMERIC(14,2) NOT NULL CHECK (amount > 0),
    payload              JSONB NOT NULL,
    posted_at            TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp()
);
CREATE INDEX journal_entry_external_ref ON erp_standin.journal_entry (external_ref);
GRANT SELECT, INSERT ON erp_standin.journal_entry TO cpgos_erp_standin;
GRANT USAGE ON SEQUENCE erp_standin.document_no TO cpgos_erp_standin;
