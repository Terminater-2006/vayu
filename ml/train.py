"""Train Vayu: 48 direct PM2.5 horizon models + three naive baselines.

Writes ml/metrics.json (scored on a chronological holdout) and
ml/models/xgb_horizons.joblib.
"""
from __future__ import annotations

import datetime as dt
import json
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
from xgboost import XGBRegressor

ROOT = Path(__file__).resolve().parent
TOP = ROOT.parent
DATA = ROOT / "data"
MODELS = ROOT / "models"
MODELS.mkdir(parents=True, exist_ok=True)

HORIZONS = list(range(1, 49))
HOLDOUT_START = pd.Timestamp("2026-01-01")
TARGET = "pm2_5"
LAGS = (1, 2, 3, 6, 12, 24)


def load() -> pd.DataFrame:
    frames = [pd.read_csv(p, parse_dates=["time"]) for p in sorted(DATA.glob("*.csv"))]
    if not frames:
        raise SystemExit("no data; run ml/fetch_history.py first")
    df = pd.concat(frames, ignore_index=True).sort_values(["city", "time"])
    return df.reset_index(drop=True)


def base_features(df: pd.DataFrame) -> pd.DataFrame:
    g = df.groupby("city", observed=True)["pm2_5"]
    out = df[["city", "time"]].copy()
    for lag in LAGS:
        out[f"lag_{lag}"] = g.shift(lag)
    out["roll_mean_6"] = g.transform(lambda s: s.shift(1).rolling(6).mean())
    out["roll_mean_24"] = g.transform(lambda s: s.shift(1).rolling(24).mean())
    out["roll_std_24"] = g.transform(lambda s: s.shift(1).rolling(24).std())

    hours = df["time"].dt.hour
    out["hour_sin"] = np.sin(2 * np.pi * hours / 24)
    out["hour_cos"] = np.cos(2 * np.pi * hours / 24)
    out["month"] = df["time"].dt.month
    out["dow"] = df["time"].dt.dayofweek
    out["is_weekend"] = (df["time"].dt.dayofweek >= 5).astype(int)
    return out


def add_city_dummies(out: pd.DataFrame) -> pd.DataFrame:
    dummies = pd.get_dummies(out["city"], prefix="city", dtype=int)
    return pd.concat([out.drop(columns=["city"]), dummies], axis=1)


def build(df: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Return (origin_frame, weather_by_time). Weather is joined at the target hour."""
    origins = add_city_dummies(base_features(df))
    weather = df[["city", "time", "temperature_2m", "relative_humidity_2m",
                  "wind_speed_10m", "wind_direction_10m", "precipitation",
                  "surface_pressure"]].copy()
    wd = np.deg2rad(weather["wind_direction_10m"].to_numpy())
    weather["wind_dir_sin"] = np.sin(wd)
    weather["wind_dir_cos"] = np.cos(wd)
    weather = weather.drop(columns=["wind_direction_10m"])
    weather["key"] = weather["city"].astype(str) + "|" + weather["time"].astype(str)
    weather = weather.drop(columns=["city", "time"]).set_index("key")
    return origins, weather


def horizon_matrix(df: pd.DataFrame, origins: pd.DataFrame, weather: pd.DataFrame,
                   h: int) -> tuple[pd.DataFrame, pd.Series, pd.Series]:
    """Features and target for origin t predicting t+h."""
    g = df.groupby("city", observed=True)
    y = g[TARGET].shift(-h)
    key = df["city"].astype(str) + "|" + (df["time"] + pd.Timedelta(hours=h)).astype(str)
    wx = weather.reindex(key).reset_index(drop=True)

    X = pd.concat([origins.reset_index(drop=True), wx.reset_index(drop=True)], axis=1)
    X = X.drop(columns=["time"])
    mask = y.notna() & X.notna().all(axis=1)
    return X[mask].reset_index(drop=True), y[mask].reset_index(drop=True), df["time"][mask].reset_index(drop=True)


def naive_frame(df: pd.DataFrame, h: int) -> pd.DataFrame:
    g = df.groupby("city", observed=True)[TARGET]
    return pd.DataFrame({
        "actual": g.shift(-h),
        "persistence": g.shift(0),
        "seasonal_weekly": g.shift(-(h - 168)),
        "rolling24": g.transform(lambda s: s.rolling(24).mean()),
        "time": df["time"].values,
        "city": df["city"].values,
    }).dropna().reset_index(drop=True)


def score(actual: np.ndarray, pred: np.ndarray) -> dict:
    err = actual - pred
    return {"mae": round(float(np.mean(np.abs(err))), 2),
            "rmse": round(float(np.sqrt(np.mean(err ** 2))), 2)}


def main() -> int:
    df = load()
    print(f"rows={len(df)} cities={df['city'].nunique()}", flush=True)
    origins, weather = build(df)

    holdout_rows, h24_pred, h24_truth, h24_time, h24_city = 0, None, None, None, None
    per_h: dict[str, dict] = {}
    models: dict[int, XGBRegressor] = {}

    for h in HORIZONS:
        X, y, t = horizon_matrix(df, origins, weather, h)
        train = t < HOLDOUT_START
        test = ~train
        Xtr, ytr, Xte, yte = X[train], y[train], X[test], y[test]
        if len(Xte) == 0 or len(Xtr) == 0:
            raise SystemExit(f"empty split at h={h}")

        m = XGBRegressor(
            n_estimators=250, max_depth=6, learning_rate=0.06,
            subsample=0.8, colsample_bytree=0.8, tree_method="hist",
            n_jobs=8, random_state=42, objective="reg:squarederror",
        )
        m.fit(Xtr, ytr)
        models[h] = m
        pred = m.predict(Xte)
        per_h[str(h)] = {"n_test": int(len(Xte)), **score(yte.to_numpy(), pred)}
        if h == 24:
            holdout_rows = int(len(Xte))
            h24_pred, h24_truth = pred, yte.to_numpy()
            h24_time = t[test].reset_index(drop=True)
            city_cols = [c for c in Xte.columns if c.startswith("city_")]
            h24_city = Xte[city_cols].idxmax(axis=1) if city_cols else None
        print(f"h={h:02d} mae={per_h[str(h)]['mae']:.1f} n={len(Xte)}", flush=True)

    joblib.dump(models, MODELS / "xgb_horizons.joblib", compress=3)
    print("saved models -> ml/models/xgb_horizons.joblib", flush=True)

    # baselines on identical h=24 rows
    nf = naive_frame(df, 24)
    nf = nf[nf["time"] >= HOLDOUT_START]
    baselines = {col: score(nf["actual"].to_numpy(), nf[col].to_numpy())
                 for col in ("persistence", "seasonal_weekly", "rolling24")}

    model_h24 = score(h24_truth, h24_pred)
    skill = 100 * (1 - model_h24["mae"] / baselines["persistence"]["mae"])

    by_city = {}
    if h24_city is not None:
        cities = h24_city.str.replace("city_", "", regex=False)
        for c in sorted(cities.unique()):
            sel = (cities == c).to_numpy()
            sub = nf[nf["city"] == c]
            if sel.sum() == 0:
                continue
            by_city[c] = {
                "n": int(sel.sum()),
                "xgboost_mae": score(h24_truth[sel], np.asarray(h24_pred)[sel])["mae"],
                "persistence_mae": score(sub["actual"].to_numpy(), sub["persistence"].to_numpy())["mae"],
            }

    booster = models[24].get_booster()
    gains = booster.get_score(importance_type="gain")
    names = booster.feature_names or list(gains)
    imp = sorted(zip(names, [gains.get(n, 0.0) for n in names]),
                 key=lambda kv: kv[1], reverse=True)[:10]

    h24_baseline_rows = len(nf)
    metrics = {
        "generated_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
        "target": "pm2_5",
        "unit": "ug/m3",
        "cities": sorted(df["city"].unique().tolist()),
        "train_span": [str(df["time"].min().date()), "2025-12-31"],
        "holdout_span": [str(HOLDOUT_START.date()), str(df["time"].max().date())],
        "primary_horizon_hours": 24,
        "rows_total": int(len(df)),
        "h24": {
            "n": holdout_rows,
            "n_baseline_rows": h24_baseline_rows,
            "xgboost": model_h24,
            "baselines": baselines,
            "skill_vs_persistence_pct": round(skill, 1),
        },
        "horizons": per_h,
        "by_city_h24": by_city,
        "feature_importance_gain": [{"feature": f, "gain": round(g, 1)} for f, g in imp],
    }
    body = json.dumps(metrics, indent=2)
    (ROOT / "metrics.json").write_text(body, encoding="utf-8")
    (TOP / "metrics.json").write_text(body, encoding="utf-8")
    print(json.dumps(metrics["h24"], indent=2), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
