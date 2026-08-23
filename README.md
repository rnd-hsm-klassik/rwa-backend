# rwa-backend

Telemetry backend for the RWA / H.E.I. installation. See `PROJECT-PLAN.md` for the
system architecture and event schema, and `CLAUDE.md` for working conventions.

## Quick start

1. `cp .env.example .env` and fill in domain, email, passwords, ingest token
2. Point DNS for `$DOMAIN` at this EC2 instance; open ports 80/443
3. `docker compose up -d --build`
4. Grafana at `https://$DOMAIN/grafana`, ingest health at `https://$DOMAIN/v1/health`
5. Generate synthetic data while building dashboards:
   `python3 scripts/fake_data.py --url https://$DOMAIN --token $INGEST_TOKEN --lat <site-lat> --lon <site-lon>`

## Connecting to Postgres (TablePlus / pgAdmin 4)

Postgres is never exposed to the internet. It is bound to the EC2 host's loopback
interface only (`127.0.0.1:5432`, see `docker-compose.yml`), so all remote access
goes through an SSH tunnel to the instance.

Connection parameters (as seen from the EC2 host, i.e. the far end of the tunnel):

| Setting  | Value                                    |
| -------- | ---------------------------------------- |
| Host     | `127.0.0.1`                              |
| Port     | `5432`                                   |
| Database | `rwa`                                    |
| User     | `rwa`                                    |
| Password | `POSTGRES_PASSWORD` from `.env`          |
| SSL      | off (the SSH tunnel provides encryption) |

### Option A — built-in SSH tunnel (recommended)

Both TablePlus and pgAdmin 4 can open the tunnel on their own:

- **TablePlus**: in the connection dialog enable **Over SSH**. SSH host = the
  instance (`$DOMAIN` or its public IP), SSH user = your EC2 login user, auth
  via your key file. Then fill in the Postgres parameters above.
- **pgAdmin 4**: in the server dialog, fill the **Connection** tab with the
  parameters above, then on the **SSH Tunnel** tab enable tunneling with the same
  SSH host/user/key.

### Option B — manual tunnel

```bash
ssh -N -L 5433:127.0.0.1:5432 admin@$DOMAIN
```

Leave that running, then point any client at `localhost:5433` (local port 5433
avoids clashing with a Postgres running on your machine) with the database/user/
password from the table above.

For quick ad-hoc queries you can skip the tunnel entirely and use psql on the
instance: `docker compose exec db psql -U rwa rwa`.

## Diagnostic queries

The schema (see `db/init/001_schema.sql`) has two hypertables: `gnss_fix` (1 Hz
typed GNSS stream) and `events` (heartbeats, errors, everything else). Both carry
`device_id` (the unit label), `session_id` (one UUID per app launch, minted by the app) and
`soundwalk_id` (the content/project bundle being played). A few useful queries:

### Soundwalk sessions and their duration

One row per walk session, with its time range. Uses both tables so sessions
without GNSS fixes (e.g. indoor tests) still show up:

```sql
WITH activity AS (
    SELECT session_id, device_id, regexp_replace(soundwalk_id, '^.*/(.*)', '\1') as soundwalk_id, time FROM gnss_fix
    UNION ALL
    SELECT session_id, device_id, regexp_replace(soundwalk_id, '^.*/(.*)', '\1') as soundwalk_id, time FROM events
)
SELECT
    session_id,
    device_id,
    max(soundwalk_id)     AS soundwalk_id,   -- constant within a session
    min(time)             AS started_at,
    max(time)             AS ended_at,
    max(time) - min(time) AS duration
FROM activity
GROUP BY session_id, device_id
ORDER BY started_at DESC;
```

### Which soundwalk each device used, and when

One row per device × soundwalk × session, i.e. every contiguous stretch a device
spent on a given content bundle:

```sql
WITH activity AS (
    SELECT device_id, regexp_replace(soundwalk_id, '^.*/(.*)', '\1') as soundwalk_id, session_id, time FROM gnss_fix
    UNION ALL
    SELECT device_id, regexp_replace(soundwalk_id, '^.*/(.*)', '\1') as soundwalk_id, session_id, time FROM events
)
SELECT
    device_id,
    soundwalk_id,
    session_id,
    min(time)             AS from_time,
    max(time)             AS to_time,
    max(time) - min(time) AS duration
FROM activity
WHERE soundwalk_id IS NOT NULL
GROUP BY device_id, soundwalk_id, session_id
ORDER BY device_id, from_time;
```

Rolled up to one row per device × soundwalk (first/last use, session count):

```sql
WITH activity AS (
    SELECT device_id, regexp_replace(soundwalk_id, '^.*/(.*)', '\1') as soundwalk_id, session_id, time FROM gnss_fix
    UNION ALL
    SELECT device_id, regexp_replace(soundwalk_id, '^.*/(.*)', '\1') as soundwalk_id, session_id, time FROM events
)
SELECT
    device_id,
    soundwalk_id,
    min(time)                  AS first_used,
    max(time)                  AS last_used,
    count(DISTINCT session_id) AS sessions
FROM activity
WHERE soundwalk_id IS NOT NULL
GROUP BY device_id, soundwalk_id
ORDER BY device_id, first_used;
```
