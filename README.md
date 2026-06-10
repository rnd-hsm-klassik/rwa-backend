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
