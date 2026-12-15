"""Run the trained horizon models for the next 48 hours in each city.

Writes ml/forecast.json (source of truth) and ./forecast.json (served by the site).
Weather for future hours comes from the Open-Meteo forecast API, which is the
same provider the archived training features came from.
"""
from __future__ import annotations

import datetime as dt
import json
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
import requests

ROOT = Path(__file__).resolve().parent
TOP = ROOT.parent
MODELS = ROOT / "models" / "xgb_horizons.joblib"

CITIES = [
    ("Mumbai", 19.0760, 72.8777),
    ("Thane", 19.2183, 72.9781),
    ("Navi Mumbai", 19.0330, 73.0297),
    ("Pune", 18.5204, 73.8567),
    ("Delhi", 28.6139, 77.2090),
]

AQ_URL = "https://air-quality-api.open-meteo.com/v1/air-quality"
WX_URL = "https://api.open-meteo.com/v1/forecast"

# US EPA PM2.5 -> AQI breakpoints (24h average concentrations, ug/m3)
BREAKS = [
    (0.0, 12.0, 0, 50, "Good"),
    (12.1, 35.4, 51, 100, "Moderate"),
    (35.5, 55.4, 101, 150, "Unhealthy for Sensitive Groups"),
    (55.5, 150.4, 151, 200, "Unhealthy"),
    (150.5, 250.4, 201, 300, "Very Unhealthy"),
    (250.5, 350.4, 301, 400, "Hazardous"),
    (350.5, 500.4, 401, 500, "Hazardous"),
]
ADVICE = {
    "Good": "Outdoor activity is fine all day.",
    "Moderate": "Sensitive groups should limit long outdoor exertion.",
    "Unhealthy for Sensitive Groups": "Children, elderly and asthma patients should stay indoors at peak hours.",
    "Unhealthy": "Avoid outdoor exercise. Keep windows closed during peak hours.",
    "Very Unhealthy": "Stay indoors. Use a purifier or a well-fitted mask if you must travel.",
    "Hazardous": "Avoid all outdoor activity. Seal windows and run a purifier.",
}


def to_aqi(pm: float) -> tuple[int, str]:
    for lo, hi, alo, ahi, label in BREAKS:
        if pm <= hi:
            aqi = alo + (pm - lo) / (hi - lo) * (ahi - alo)
            return int(round(max(0, min(500, aqi)))), label
    return 500, "Hazardous"


def get(url: str, params: dict) -> dict:
    r = requests.get(url, params=params, timeout=60)
    r.raise_for_status()
    return r.json()


def city_frame(name: str, lat: float, lon: float) -> tuple[pd.DataFrame, pd.DataFrame]:
    aq = get(AQ_URL, {
        "latitude": lat, "longitude": lon, "timezone": "Asia/Kolkata",
        "past_days": 3, "forecast_days": 3,
        "hourly": "pm2_5,us_aqi",
    })
    wx = get(WX_URL, {
        "latitude": lat, "longitude": lon, "timezone": "Asia/Kolkata",
        "forecast_days": 4,
        "hourly": "temperature_2m,relative_humidity_2m,wind_speed_10m,"
                  "wind_direction_10m,precipitation,surface_pressure",
    })
    a = pd.DataFrame(aq["hourly"]).rename(columns={"time": "time"})
    w = pd.DataFrame(wx["hourly"])
    a["time"] = pd.to_datetime(a["time"])
    w["time"] = pd.to_datetime(w["time"])
    return a, w


def origin_features(hist: pd.DataFrame, origin: pd.Timestamp) -> dict:
    s = hist.set_index("time")["pm2_5"].sort_index()
    s = s[s.index <= origin]
    f: dict[str, float] = {}
    for lag in (1, 2, 3, 6, 12, 24):
        f[f"lag_{lag}"] = float(s.iloc[-lag])
    f["roll_mean_6"] = float(s.iloc[-7:-1].mean())
    f["roll_mean_24"] = float(s.iloc[-25:-1].mean())
    f["roll_std_24"] = float(s.iloc[-25:-1].std())
    hours = origin.hour
    f["hour_sin"] = float(np.sin(2 * np.pi * hours / 24))
    f["hour_cos"] = float(np.cos(2 * np.pi * hours / 24))
    f["month"] = int(origin.month)
    f["dow"] = int(origin.dayofweek)
    f["is_weekend"] = int(origin.dayofweek >= 5)
    return f


def main() -> int:
    models = joblib.load(MODELS)
    out = {"generated_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
           "unit": "ug/m3", "horizon_hours": 48, "cities": {}}

    for name, lat, lon in CITIES:
        a, w = city_frame(name, lat, lon)
        now = pd.Timestamp.now(tz="Asia/Kolkata").tz_localize(None).floor("h")
        obs = a[a["time"] <= now].dropna(subset=["pm2_5"])
        origin = obs["time"].max()
        base = origin_features(obs, origin)

        wx = w.set_index("time").sort_index()
        wx = wx[~wx.index.duplicated()]
        series = []
        for h in range(1, 49):
            target = origin + pd.Timedelta(hours=h)
            row = dict(base)
            idx = int(wx.index.get_indexer([target], method="nearest")[0])
            r = wx.iloc[idx]
            wd = np.deg2rad(float(r["wind_direction_10m"]))
            row.update({
                "temperature_2m": float(r["temperature_2m"]),
                "relative_humidity_2m": float(r["relative_humidity_2m"]),
                "wind_speed_10m": float(r["wind_speed_10m"]),
                "precipitation": float(r["precipitation"]),
                "surface_pressure": float(r["surface_pressure"]),
                "wind_dir_sin": float(np.sin(wd)),
                "wind_dir_cos": float(np.cos(wd)),
            })
            for cname, _lat, _lon in CITIES:
                row[f"city_{cname}"] = 1 if cname == name else 0

            X = pd.DataFrame([row])[models[1].feature_names_in_.tolist()]
            pm = float(models[h].predict(X)[0])
            pm = max(0.0, round(pm, 1))
            aqi, label = to_aqi(pm)
            series.append({"time": target.isoformat(timespec="minutes"),
                           "pm2_5": pm, "aqi": aqi, "category": label})

        first24 = series[:24]
        peak = max(first24, key=lambda x: x["pm2_5"])
        best_i = min(range(len(first24) - 3), key=lambda i: np.mean([x["pm2_5"] for x in first24[i:i + 3]]))
        best = first24[best_i:best_i + 3]
        cur_pm = float(obs["pm2_5"].iloc[-1])
        cur_aqi, cur_label = to_aqi(cur_pm)

        out["cities"][name] = {
            "lat": lat, "lon": lon,
            "origin": origin.isoformat(timespec="minutes"),
            "current": {"pm2_5": round(cur_pm, 1), "aqi": cur_aqi, "category": cur_label},
            "forecast": series,
            "peak_next_24h": peak,
            "best_window": {"from": best[0]["time"], "to": best[-1]["time"],
                            "mean_pm2_5": round(float(np.mean([x["pm2_5"] for x in best])), 1)},
            "advisory": {"level": cur_label, "text": ADVICE[cur_label],
                         "forecast_level": peak["category"], "forecast_text": ADVICE[peak["category"]]},
        }
        print(f"{name}: origin {origin} current {cur_pm:.1f} peak24 {peak['pm2_5']:.1f}", flush=True)

    body = json.dumps(out, indent=2)
    (ROOT / "forecast.json").write_text(body, encoding="utf-8")
    (TOP / "forecast.json").write_text(body, encoding="utf-8")
    print("wrote ml/forecast.json and forecast.json", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
