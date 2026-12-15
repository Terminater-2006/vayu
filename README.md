# Vayu

Air quality forecasting and action advisory for Mumbai.

**Live:** https://terminater-2006.github.io/vayu/
**Report:** `docs/report_final.html` (PDF: `SDG_Vayu_Aditya manchare.pdf`)

## What it does

Vayu forecasts PM2.5 for the next 48 hours across five cities — Mumbai, Thane,
Navi Mumbai, Pune and Delhi — and turns the forecast into a decision: what the
peak will be, how bad it is for your lungs, and the cleanest three-hour window
to be outside.

Most air-quality dashboards tell you the current AQI. Vayu tells you tomorrow's,
states how wrong it has been on a held-out year, and tells you what to do about it.

## Architecture

Static site, no backend, no build step. The model runs offline and publishes a
JSON file the site reads.

```
Open-Meteo (CAMS)  ->  ml/fetch_history.py  ->  ml/data/*.csv
                                                      |
                                              ml/train.py  ->  ml/metrics.json
                                                      |         ml/models/*.joblib
                                           ml/export_forecast.py  ->  forecast.json
                                                      |
                                    index.html / app.js / style.css  ->  GitHub Pages
```

## Model

48 direct XGBoost regressors, one per forecast hour 1..48. Direct (not recursive)
so an error at +1h cannot propagate into +2h, and so each horizon has its own
measured error, which is what the chart's uncertainty band is drawn from.

Features: PM2.5 lags (1, 2, 3, 6, 12, 24h), 6h/24h rolling mean, 24h rolling
standard deviation, meteorology at the target hour (temperature, humidity, wind
speed and direction, precipitation, pressure), calendar terms, and city one-hot.

Trained on 2023-01-01 onwards. Scored on a strictly chronological holdout that it
never sees during training.

## Baselines it is measured against

Persistence, weekly seasonal naive, and 24h rolling mean. All three are in the UI
next to the model, because a forecast without a stated error is an assertion.

## Reproduce

```bash
pip install -r requirements.txt
python ml/fetch_history.py     # ~5 min, writes ml/data/*.csv (git-ignored)
python ml/train.py             # ~8 min, writes ml/metrics.json + ml/models/
python ml/export_forecast.py   # writes forecast.json
python ml/fill_report.py       # fills docs/report_final.html from metrics.json
```

Then serve the repo root over HTTP (the site fetches JSON, so `file://` will not work):

```bash
python -m http.server 8000
```

## Data and limitations

- Target is CAMS reanalysis through Open-Meteo, not a CPCB ground station. The
  model learns the grid-cell average, not a roadside monitor.
- `boundary_layer_height` is not returned by the historical archive (100% null),
  so it is not a feature. It was dropped, not imputed.
- Weather features use the forecast at the target hour, which assumes a weather
  forecast is available at prediction time. That holds for Open-Meteo.

## SDG mapping

SDG 11.6.2 (fine particulate matter in cities) for the measurement, SDG 3.9
(deaths and illness from air pollution) for the health advisory.
