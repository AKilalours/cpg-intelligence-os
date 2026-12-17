-- On-demand features from three sources in one call (docs/decisions.md 153).
-- Every payload fetched from the external API is kept with its fetch time, so a training job can read what the
-- API said "as of" any moment: the latest payload fetched at or before it. A fetch that returns the same payload
-- as the latest one on file adds no row.
CREATE TABLE external_feature_snapshot (
    source      TEXT NOT NULL,               -- e.g. 'nager-public-holidays'
    key         TEXT NOT NULL,               -- e.g. 'US-2016'
    fetched_at  TIMESTAMPTZ NOT NULL,        -- from the caller's clock (a replay stamps replay time)
    payload     JSONB NOT NULL,
    sha256      TEXT NOT NULL,
    PRIMARY KEY (source, key, fetched_at)
);

-- The warehouse read takes one store's few latest weeks; without this it scans the store's whole history.
CREATE INDEX sales_obs_store_week_idx ON sales_observation (store_id, obs_date) INCLUDE (units)
    WHERE granularity = 'week';

GRANT SELECT, INSERT ON external_feature_snapshot TO cpgos_engine;
GRANT SELECT ON external_feature_snapshot TO cpgos_reviewer;
