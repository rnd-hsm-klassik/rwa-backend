# CLAUDE.md — rwa-backend

Telemetry backend for the rwa audio-AR installation: ~10 units (an ESP32-based
*headset assembly* plus an iPhone running RWA Player, the gateway app) stream
structured events to this stack. Goals: error tracking, live fleet view, and RTK
GNSS quality statistics (dead-zone heatmaps over the installation map). Read
`PROJECT-PLAN.md` first — §1.1 is the glossary (`device_id` = the *unit* label
`rwa-hs-N`; "device" in SQL means the unit), §4 defines the event schema
(cross-repo contract with `rtk-rover` and `rwa-player`), §7 describes this stack.

## Stack

docker-compose on a single AWS EC2 instance:

- `traefik` — TLS (Let's Encrypt), routes `/v1/*` → ingest, `/grafana` → Grafana
- `db` — TimescaleDB (pg16), schema auto-applied from `db/init/` on first start
- `ingest` — FastAPI service (`ingest/main.py`), `POST /v1/batch`
- `grafana` — datasource provisioned from `grafana/provisioning/`

## Commands

- First run: `cp .env.example .env` (fill in), point DNS at the instance, then
  `docker compose up -d --build`
- Logs: `docker compose logs -f ingest`
- psql: `docker compose exec db psql -U rwa rwa`
- Health: `curl https://$DOMAIN/v1/health`
- Synthetic traffic for dashboard building:
  `python3 scripts/fake_data.py --url https://$DOMAIN --token $INGEST_TOKEN --lat <site> --lon <site>`
- Schema changes after first boot: `db/init/` only runs on an empty volume. Additive
  changes are numbered files in `db/migrations/`, applied by hand once per deployment
  (`docker compose exec -T db psql -U rwa rwa < db/migrations/NNN_*.sql`) **and** folded
  into `db/init/001_schema.sql` so fresh volumes match. Applied so far on production:
  none. `002_gnss_fix_source_dev_seq.sql` is pending.

## Conventions & constraints

- The ingest service stays dumb: auth, validate, bulk insert. Business logic lives
  in SQL/Grafana. Resist adding processing here.
- Inserts are idempotent via `ON CONFLICT DO NOTHING` on
  `(device_id, session_id, seq, time)` — never break this; client retry safety
  depends on it. `seq` is assigned by the app (its SQLite row id, PROJECT-PLAN.md
  §4.2); `session_id` only guards against a counter restart after a reinstall,
  and `time` is in the index because Timescale requires the partition column.
  Duplicates are dropped silently: the response's `accepted_*` counts are the
  rows submitted, not the rows inserted.
- Every event carries `source` (`rtk_headtracker` / `headtracker` / `phone` /
  `creator`); firmware-created events additionally carry `dev_seq` and
  `t_dev_ms` (per-boot counters, diagnostic only). On `gnss_fix` these are typed
  columns (`source`, `dev_seq`; NULL on rows from pre-v3 app builds); in the
  generic `events` table they stay inside `payload`.
- Unknown event types are stored in `events` with full payload — additive schema
  evolution must keep working (PROJECT-PLAN.md §4.4).
- `gnss_fix` is the hot table for Geomap dashboards; new query patterns should get
  indexes there, not JSONB extraction in `events`.
- Postgres is never exposed publicly; Grafana reads it over the compose network.
- Secrets live in `.env` (gitignored); the ingest bearer token is shared with the
  iOS app config.

## Dashboards to build (Grafana, provision as JSON under grafana/provisioning/dashboards/)

1. Dead-zone map: Geomap on `gnss_fix` where `source = 'rtk_headtracker'`, color by
   `carr_soln`; layer 2 filtered to `corr_age_ms > 5000` (GNSS dead zone vs.
   correction-delivery gap)
2. Live fleet: `SELECT * FROM last_fix_per_device`
3. Unit health: heartbeat recency (`last_heartbeat_per_device`), error counts,
   RTK-fixed percentage, NTRIP reconnects
4. Alerts: no heartbeat > 5 min per unit; any `events.severity >= 2`; disk usage

## Ops

- Nightly backup: host cron → `scripts/backup.sh` (pg_dump → S3, needs instance
  role with s3:PutObject and `RWA_BACKUP_BUCKET` env)
- 2-month run, no retention policy; compression after 7 days is configured

## Future (groundwork only — do not build yet)

- Soundwalk content OTA: serve versioned asset-bundle manifests (likely S3 +
  a small manifest endpoint here). Keep routing space under `/v1/content/` free.
- Firmware OTA artifacts: same idea, `/v1/firmware/`.
