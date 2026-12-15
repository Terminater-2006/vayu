"""Fetch hourly air-quality + weather history for the five Vayu cities.

Writes ml/data/<city>.csv (one row per hour, Asia/Kolkata).
Source: Open-Meteo air-quality API (CAMS) and archive API.
"""
from __future__ import annotations

import datetime as dt
import sys
import time
from pathlib import Path

import pandas as pd
import requests

ROOT = Path(__file__).resolve().parent
OUT = ROOT / "data"
OUT.mkdir(parents=True, exist_ok=True)

CITIES = [
    ("Mumbai", 19.0760, 72.8777),
    ("Thane", 19.2183, 72.9781),
    ("Navi Mumbai", 19.0330, 73.0297),
    ("Pune", 18.5204, 73.8567),
    ("Delhi", 28.6139, 77.2090),
]

AQ_URL = "https://air-quality-api.open-meteo.com/v1/air-quality"
WX_URL = "https://archive-api.open-meteo.com/v1/archive"
AQ_VARS = "pm2_5,pm10,us_aqi,nitrogen_dioxide,sulphur_dioxide,carbon_monoxide,ozone"
WX_VARS = "temperature_2m,relative_humidity_2m,wind_speed_10m,wind_direction_10m,precipitation,surface_pressure"

START = dt.date(2023, 1, 1)
END = dt.date.today() - dt.timedelta(days=1)


def _get(url: str, params: dict, tries: int = 3) -> dict:
    last: Exception | None = None
    for i in range(tries):
        try:
            r = requests.get(url, params=params, timeout=90)
            r.raise_for_status()
            return r.json()
        except Exception as exc:  # noqa: BLE001 - retry any transport error
            last = exc
            time.sleep(2 + i * 3)
    raise RuntimeError(f"request failed: {url} {params}: {last}")


def _chunks() -> list[tuple[dt.date, dt.date]]:
    out, cur = [], START
    while cur <= END:
        stop = min(dt.date(cur.year, 12, 31), END)
        out.append((cur, stop))
        cur = stop + dt.timedelta(days=1)
    return out


def fetch_city(name: str, lat: float, lon: float) -> pd.DataFrame:
    frames = []
    for lo, hi in _chunks():
        common = {
            "latitude": lat, "longitude": lon,
            "start_date": lo.isoformat(), "end_date": hi.isoformat(),
            "timezone": "Asia/Kolkata",
        }
        aq = _get(AQ_URL, {**common, "hourly": AQ_VARS})
        wx = _get(WX_URL, {**common, "hourly": WX_VARS})
        a = pd.DataFrame(aq["hourly"]).rename(columns={"time": "time"})
        w = pd.DataFrame(wx["hourly"])
        frames.append(a.merge(w, on="time", how="left"))
        print(f"  {name} {lo.year}: {len(a)} h", flush=True)
    df = pd.concat(frames, ignore_index=True)
    df["time"] = pd.to_datetime(df["time"])
    df = df.drop_duplicates("time").sort_values("time").reset_index(drop=True)
    df.insert(0, "city", name)
    return df


def main() -> int:
    for name, lat, lon in CITIES:
        print(f"[{name}]", flush=True)
        df = fetch_city(name, lat, lon)
        df.to_csv(OUT / f"{name.lower().replace(' ', '_')}.csv", index=False)
        print(f"  -> {len(df)} rows, pm2_5 nulls {int(df['pm2_5'].isna().sum())}", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
