"""rwa ingest service — POST /v1/batch

Receives gzipped JSON event batches from rwa-player (see PROJECT-PLAN.md §4),
authenticates with a static bearer token, routes gnss_fix events into the typed
table and everything else into the generic events table. Inserts are idempotent
(ON CONFLICT DO NOTHING on the dedup index), so client retries are safe.
"""

import gzip
import json
import logging
import os
from contextlib import asynccontextmanager
from datetime import datetime

import asyncpg
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse

DATABASE_URL = os.environ["DATABASE_URL"]
INGEST_TOKEN = os.environ["INGEST_TOKEN"]
MAX_BODY_BYTES = 5 * 1024 * 1024
MAX_EVENTS_PER_BATCH = 2000

log = logging.getLogger("ingest")
logging.basicConfig(level=logging.INFO)

GNSS_COLS = (
    "time", "device_id", "session_id", "seq", "t_dev_ms", "soundwalk_id",
    "fw_version", "lat", "lon", "height_m", "fix_type", "carr_soln",
    "h_acc_mm", "v_acc_mm", "num_sv", "pdop", "corr_age_ms",
    "source", "dev_seq",
)
EVENT_COLS = (
    "time", "device_id", "session_id", "seq", "t_dev_ms", "soundwalk_id",
    "fw_version", "app_version", "type", "severity", "payload",
)
# Envelope/common fields; everything else an event carries goes into payload.
# `source` and `dev_seq` (PROJECT-PLAN.md §4.2) deliberately stay in payload
# for the generic table; they get typed columns only on gnss_fix.
NON_PAYLOAD_KEYS = {"seq", "time", "t_dev_ms", "type", "severity"}

# gnss_fix.h_acc_mm/v_acc_mm are int4 in the db; the u-blox module reports
# these as uint32 and saturates to 0xFFFFFFFF when it has no fix at all,
# which overflows int4. Store NULL rather than clamping:
# the saturated value means "no accuracy estimate", not "a very bad one", and
# fix_type/carr_soln already flag the fix as unusable.
INT32_MAX = 2147483647

def _int32_or_null(value):
    if value is None:
        return None
    value = int(value)
    return value if value <= INT32_MAX else None


@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.pool = await asyncpg.create_pool(DATABASE_URL, min_size=1, max_size=5)
    yield
    await app.state.pool.close()


app = FastAPI(lifespan=lifespan)


def _parse_time(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


@app.get("/v1/health")
async def health(request: Request):
    async with request.app.state.pool.acquire() as conn:
        await conn.fetchval("SELECT 1")
    return {"ok": True}


@app.post("/v1/batch")
async def batch(request: Request):
    auth = request.headers.get("authorization", "")
    if auth != f"Bearer {INGEST_TOKEN}":
        raise HTTPException(status_code=401, detail="invalid token")

    body = await request.body()
    if len(body) > MAX_BODY_BYTES:
        raise HTTPException(status_code=413, detail="body too large")
    if request.headers.get("content-encoding", "").lower() == "gzip":
        try:
            body = gzip.decompress(body)
        except OSError:
            raise HTTPException(status_code=400, detail="bad gzip")

    try:
        envelope = json.loads(body)
    except json.JSONDecodeError:
        raise HTTPException(status_code=400, detail="bad json")

    if envelope.get("schema") != 1:
        raise HTTPException(status_code=400, detail="unsupported schema version")
    try:
        device_id = str(envelope["device_id"])
        session_id = str(envelope["session_id"])
        raw_events = envelope["events"]
    except KeyError as exc:
        raise HTTPException(status_code=400, detail=f"missing field {exc}")
    if not isinstance(raw_events, list) or len(raw_events) > MAX_EVENTS_PER_BATCH:
        raise HTTPException(status_code=400, detail="events must be a list <= 2000")

    soundwalk_id = envelope.get("soundwalk_id")
    fw_version = envelope.get("fw_version")
    app_version = envelope.get("app_version")

    gnss_rows, event_rows, rejected = [], [], 0
    for ev in raw_events:
        try:
            common = (
                _parse_time(ev["time"]), device_id, session_id, int(ev["seq"]),
                ev.get("t_dev_ms"), soundwalk_id, fw_version,
            )
            if ev["type"] == "gnss_fix":
                gnss_rows.append(common + (
                    float(ev["lat"]), float(ev["lon"]), ev.get("height_m"),
                    ev.get("fix_type"), ev.get("carr_soln"),
                    _int32_or_null(ev.get("h_acc_mm")), _int32_or_null(ev.get("v_acc_mm")),
                    ev.get("num_sv"), ev.get("pdop"), ev.get("corr_age_ms"),
                    ev.get("source"), ev.get("dev_seq"),
                ))
            else:
                payload = {k: v for k, v in ev.items() if k not in NON_PAYLOAD_KEYS}
                event_rows.append(common + (
                    app_version, str(ev["type"]), ev.get("severity"),
                    json.dumps(payload),
                ))
        except (KeyError, TypeError, ValueError):
            rejected += 1

    pool = request.app.state.pool
    async with pool.acquire() as conn:
        async with conn.transaction():
            if gnss_rows:
                await conn.executemany(
                    f"""INSERT INTO gnss_fix ({", ".join(GNSS_COLS)})
                        VALUES ({", ".join(f"${i+1}" for i in range(len(GNSS_COLS)))})
                        ON CONFLICT (device_id, session_id, seq, time) DO NOTHING""",
                    gnss_rows,
                )
            if event_rows:
                await conn.executemany(
                    f"""INSERT INTO events ({", ".join(EVENT_COLS)})
                        VALUES ({", ".join(f"${i+1}" for i in range(len(EVENT_COLS) - 1))}, ${len(EVENT_COLS)}::jsonb)
                        ON CONFLICT (device_id, session_id, seq, time) DO NOTHING""",
                    event_rows,
                )

    if rejected:
        log.warning("batch from %s: rejected %d malformed events", device_id, rejected)
    return JSONResponse({
        "accepted_gnss": len(gnss_rows),
        "accepted_events": len(event_rows),
        "rejected": rejected,
    })
