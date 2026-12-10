-- Cache the webhookUrl returned by EnergyID /hello with each token.
-- Applied idempotently from token_store._ensure_schema_columns() because
-- ensure_db re-runs every *.sql file and SQLite ALTER must not fail on repeat.
SELECT 1;
