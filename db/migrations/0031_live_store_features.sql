-- Live per-store features from a local stream, read "as of" a day for training (docs/decisions.md 151).
-- A week of POS data is known from week start + 9 days (decision 142). The consumer keeps one live row per store,
-- updated from the events, and copies it into store_feature_history, stamped with the day it was valid for, just
-- before the store's first event for a later day. The training read never touches these two tables: it
-- recomputes the same numbers from retailer_pos_week, so comparing the two proves they agree.

-- One row per stream event the consumer applied. Written in the same transaction as the POS row and features it
-- changed; a replayed event (same topic, partition, offset) is skipped, never counted twice.
CREATE TABLE feature_stream_receipt (
    topic        TEXT NOT NULL,
    partition    INTEGER NOT NULL,
    "offset"     BIGINT NOT NULL,
    store_id     BIGINT NOT NULL,
    sku_id       BIGINT NOT NULL,
    week_start   DATE NOT NULL,
    produced_at  TIMESTAMPTZ NOT NULL,
    PRIMARY KEY (topic, partition, "offset")
);

CREATE TABLE store_feature_live (
    store_id        BIGINT PRIMARY KEY REFERENCES store,
    valid_day       DATE NOT NULL,             -- the latest day whose weeks are applied
    last_week       DATE NOT NULL,             -- latest known week's start
    units_last_week BIGINT NOT NULL,           -- all items, that week
    units_4wk       BIGINT NOT NULL,           -- the 4 calendar weeks ending last_week
    weeks_in_4wk    INTEGER NOT NULL,          -- how many of those 4 weeks have any row
    weeks_known     INTEGER NOT NULL,          -- weeks with any row, in total
    recent          JSONB NOT NULL,            -- {week_start: units} for those 4 weeks: the running totals
    late_events     INTEGER NOT NULL DEFAULT 0, -- events for a day earlier than valid_day (decision 151 limits)
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp()
);

CREATE TABLE store_feature_history (
    store_id        BIGINT NOT NULL REFERENCES store,
    valid_day       DATE NOT NULL,             -- valid from this day until the next history row or the live row
    last_week       DATE NOT NULL,
    units_last_week BIGINT NOT NULL,
    units_4wk       BIGINT NOT NULL,
    weeks_in_4wk    INTEGER NOT NULL,
    weeks_known     INTEGER NOT NULL,
    recorded_at     TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (store_id, valid_day)
);

-- Read-only for the reviewer and the engine; only the stream consumer (the owner role) writes.
GRANT SELECT ON store_feature_live, store_feature_history, feature_stream_receipt TO cpgos_reviewer, cpgos_engine;
