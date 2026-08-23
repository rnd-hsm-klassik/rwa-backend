#!/usr/bin/env python3
"""Synthetic telemetry generator — build Grafana dashboards before any firmware exists.

Simulates N units (RTK headtracker assembly + phone, PROJECT-PLAN.md §1.1) doing
a random walk around a center point, with patches of degraded RTK (float/none)
and occasional NTRIP dropouts, posting real batches to the ingest endpoint
every few seconds. Events look like what RWA Player uploads: `seq` is the
app's own counter, firmware-created events carry `source: rtk_headtracker`,
`dev_seq` and `t_dev_ms` (§4.2).

Usage:
    pip install requests
    python3 scripts/fake_data.py --url https://<DOMAIN> --token <INGEST_TOKEN> \
        --lat 47.55515586780925 --lon 7.587013699303694 --devices 4
"""

import argparse
import gzip
import json
import math
import random
import time
import uuid
from datetime import datetime, timezone

import requests


def now_iso():
    return datetime.now(timezone.utc).isoformat()


class FakeUnit:
    def __init__(self, device_id, lat, lon):
        self.device_id = device_id
        self.session_id = str(uuid.uuid4())
        self.lat = lat + random.uniform(-0.001, 0.001)
        self.lon = lon + random.uniform(-0.001, 0.001)
        self.heading = random.uniform(0, 2 * math.pi)
        self.seq = 0       # the app's counter (store row id): the dedup key
        self.dev_seq = 0   # the firmware's per-boot frame counter: diagnostic
        self.boot = time.monotonic()
        self.ntrip_ok = True
        # A fixed "dead zone" southwest of center for this run
        self.dead_lat = lat - 0.0006
        self.dead_lon = lon - 0.0008

    def in_dead_zone(self):
        return (abs(self.lat - self.dead_lat) < 0.0004
                and abs(self.lon - self.dead_lon) < 0.0004)

    def step(self):
        self.heading += random.uniform(-0.4, 0.4)
        step_m = random.uniform(0.5, 1.4)  # walking speed at 1 Hz
        self.lat += (step_m * math.cos(self.heading)) / 111_111
        self.lon += (step_m * math.sin(self.heading)) / (111_111 * math.cos(math.radians(self.lat)))

    def firmware_common(self):
        """Common fields of an event created by the RTK headtracker firmware."""
        self.seq += 1
        self.dev_seq += 1
        return {
            "seq": self.seq, "time": now_iso(), "source": "rtk_headtracker",
            "dev_seq": self.dev_seq,
            "t_dev_ms": int((time.monotonic() - self.boot) * 1000),
        }

    def gnss_event(self):
        if random.random() < 0.005:
            self.ntrip_ok = not self.ntrip_ok
        degraded = self.in_dead_zone() or not self.ntrip_ok
        if degraded:
            carr = random.choices([0, 1], weights=[0.3, 0.7])[0]
            h_acc = random.randint(300, 2500)
        else:
            carr = random.choices([1, 2], weights=[0.1, 0.9])[0]
            h_acc = random.randint(14, 60) if carr == 2 else random.randint(100, 400)
        return dict(self.firmware_common(), **{
            "type": "gnss_fix",
            "lat": round(self.lat, 8), "lon": round(self.lon, 8),
            "height_m": round(440 + random.uniform(-2, 2), 2),
            "fix_type": 3, "carr_soln": carr,
            "h_acc_mm": h_acc, "v_acc_mm": int(h_acc * 1.6),
            "num_sv": random.randint(14, 26), "pdop": round(random.uniform(0.9, 2.4), 2),
            "corr_age_ms": random.randint(800, 1800) if self.ntrip_ok else random.randint(6000, 30000),
        })

    def heartbeat(self):
        return dict(self.firmware_common(), **{
            "type": "heartbeat",
            "uptime_ms": int((time.monotonic() - self.boot) * 1000),
            "free_heap": random.randint(40_000, 90_000),
            "wifi_rssi": random.randint(-75, -40),
            "ntrip_connected": self.ntrip_ok,
        })


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--url", required=True, help="base URL, e.g. https://telemetry.example.org")
    p.add_argument("--token", required=True)
    p.add_argument("--lat", type=float, default=47.55515586780925)
    p.add_argument("--lon", type=float, default=7.587013699303694)
    p.add_argument("--devices", type=int, default=4)
    p.add_argument("--interval", type=float, default=5.0, help="seconds between batches")
    args = p.parse_args()

    units = [FakeUnit(f"rwa-hs-{i+1}", args.lat, args.lon) for i in range(args.devices)]
    session = requests.Session()
    session.headers.update({
        "Authorization": f"Bearer {args.token}",
        "Content-Type": "application/json",
        "Content-Encoding": "gzip",
    })

    tick = 0
    while True:
        for hs in units:
            events = []
            for _ in range(int(args.interval)):  # ~1 Hz gnss per simulated second
                hs.step()
                events.append(hs.gnss_event())
            if tick % 3 == 0:
                events.append(hs.heartbeat())
            batch = {
                "schema": 1, "device_id": hs.device_id, "session_id": hs.session_id,
                "fw_version": "0.0.0+fake", "app_version": "fake", "soundwalk_id": "walk-fake",
                "events": events,
            }
            body = gzip.compress(json.dumps(batch).encode())
            r = session.post(f"{args.url}/v1/batch", data=body, timeout=10)
            print(f"{hs.device_id}: {r.status_code} {r.text[:80]}")
        tick += 1
        time.sleep(args.interval)


if __name__ == "__main__":
    main()
