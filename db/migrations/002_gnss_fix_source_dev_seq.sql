-- Telemetry contract v3 (PROJECT-PLAN.md 2026-08-23, §4.2): every event
-- carries `source`; firmware-created events carry `dev_seq`. The typed
-- gnss_fix insert drops fields without a column, so add them. Additive and
-- nullable: no rewrite, pre-v3 rows stay NULL. The generic events table keeps
-- both fields inside payload.
--
-- Apply once on an existing deployment (db/init only runs on an empty volume):
--   docker compose exec -T db psql -U rwa rwa < db/migrations/002_gnss_fix_source_dev_seq.sql
-- Folded into db/init/001_schema.sql for fresh volumes.

ALTER TABLE gnss_fix
    ADD COLUMN IF NOT EXISTS source  text,
    ADD COLUMN IF NOT EXISTS dev_seq bigint;

CREATE INDEX IF NOT EXISTS gnss_fix_source_time ON gnss_fix (source, time DESC);
