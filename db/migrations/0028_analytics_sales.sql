-- Analyst models over real sales (docs/decisions.md, "Analyst SQL over the ledger and real sales"): cpgos_analytics may read the weekly M5 sales and the
-- product and store lists they point to. These hold no hidden truth: no labels, no evidence overlay, and the
-- claim's true store stays ungranted (0025), so every refusal tested in tests/test_dbt.py still holds.
GRANT SELECT ON sales_observation, product, store TO cpgos_analytics;
