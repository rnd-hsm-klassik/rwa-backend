-- rwa telemetry schema v1 — see PROJECT-PLAN.md §4 and §7.
-- Runs automatically on first container start (docker-entrypoint-initdb.d).
-- Later additive changes live in db/migrations/ and are folded in here as
-- well, so a fresh volume and a migrated one end up identical.

CREATE EXTENSION IF NOT EXISTS timescaledb;

-- ---------------------------------------------------------------------------
-- High-rate typed stream: one row per GNSS fix (~1 Hz per device).
-- This is the dead-zone analysis dataset.
-- ---------------------------------------------------------------------------
CREATE TABLE gnss_fix (
    time         timestamptz NOT NULL,          -- wall clock, stamped by the app
    received_at  timestamptz NOT NULL DEFAULT now(),
    device_id    text        NOT NULL,
    session_id   text        NOT NULL,
    seq          bigint      NOT NULL,          -- app-assigned (its store row id), the dedup key
    source       text,                          -- rtk_headtracker | headtracker | phone | creator; NULL = pre-v3 row
    dev_seq      bigint,                        -- firmware frame counter, per boot; NULL unless created by the firmware
    t_dev_ms     bigint,                        -- millis since assembly boot; NULL unless created by the firmware
    soundwalk_id text,
    fw_version   text,

    lat          double precision NOT NULL,
    lon          double precision NOT NULL,
    height_m     real,
    fix_type     smallint,                      -- UBX fixType (0..5)
    carr_soln    smallint,                      -- 0 none, 1 RTK float, 2 RTK fixed
    h_acc_mm     integer,
    v_acc_mm     integer,
    num_sv       smallint,
    pdop         real,
    corr_age_ms  bigint                         -- age of last RTCM applied
);

SELECT create_hypertable('gnss_fix', 'time');

-- Dedup key for idempotent batch retries (PROJECT-PLAN.md §4.2): the event
-- identity is (device_id, seq); session_id only namespaces a seq restart
-- after an app reinstall. Hypertable unique indexes must include the
-- partitioning column, hence `time` in the index.
CREATE UNIQUE INDEX gnss_fix_dedup
    ON gnss_fix (device_id, session_id, seq, time);

CREATE INDEX gnss_fix_device_time ON gnss_fix (device_id, time DESC);
CREATE INDEX gnss_fix_carr_soln_time ON gnss_fix (carr_soln, time DESC);
-- Dead-zone dashboards filter to the RTK headtracker's own fixes.
CREATE INDEX gnss_fix_source_time ON gnss_fix (source, time DESC);

-- ---------------------------------------------------------------------------
-- Generic event stream: heartbeats, errors, status changes, app events,
-- and any future/unknown event types (payload keeps full fidelity).
-- ---------------------------------------------------------------------------
CREATE TABLE events (
    time         timestamptz NOT NULL,
    received_at  timestamptz NOT NULL DEFAULT now(),
    device_id    text        NOT NULL,
    session_id   text        NOT NULL,
    seq          bigint      NOT NULL,
    t_dev_ms     bigint,
    soundwalk_id text,
    fw_version   text,
    app_version  text,

    type         text        NOT NULL,
    severity     smallint,                      -- populated for type = 'error'
    payload      jsonb       NOT NULL DEFAULT '{}'::jsonb
);

SELECT create_hypertable('events', 'time');

CREATE UNIQUE INDEX events_dedup
    ON events (device_id, session_id, seq, time);

CREATE INDEX events_type_time ON events (type, time DESC);
CREATE INDEX events_device_time ON events (device_id, time DESC);
CREATE INDEX events_severity_time ON events (severity, time DESC)
    WHERE severity IS NOT NULL;

-- ---------------------------------------------------------------------------
-- Compression: keep the most recent week uncompressed for fast dashboards;
-- older chunks compress (~10x). Harmless at our volume, nice on a small EC2 disk.
-- ---------------------------------------------------------------------------
ALTER TABLE gnss_fix SET (
    timescaledb.compress,
    timescaledb.compress_segmentby = 'device_id',
    timescaledb.compress_orderby = 'time DESC'
);
SELECT add_compression_policy('gnss_fix', INTERVAL '7 days');

ALTER TABLE events SET (
    timescaledb.compress,
    timescaledb.compress_segmentby = 'device_id',
    timescaledb.compress_orderby = 'time DESC'
);
SELECT add_compression_policy('events', INTERVAL '7 days');

-- No retention policy: the installation runs 2 months and we want everything.

-- ---------------------------------------------------------------------------
-- Convenience views for Grafana
-- ---------------------------------------------------------------------------
CREATE VIEW last_fix_per_device AS
SELECT DISTINCT ON (device_id) *
FROM gnss_fix
ORDER BY device_id, time DESC;

CREATE VIEW last_heartbeat_per_device AS
SELECT DISTINCT ON (device_id) device_id, time, fw_version, payload
FROM events
WHERE type = 'heartbeat'
ORDER BY device_id, time DESC;
