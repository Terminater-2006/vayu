/* Vayu — air quality forecast dashboard.
   Reads forecast.json (model output) and metrics.json (holdout scores).
   Live weather and observed PM2.5 come straight from Open-Meteo. */

const CAT_COLOR = {
  "Good": "#16a34a",
  "Moderate": "#ca8a04",
  "Unhealthy for Sensitive Groups": "#ea580c",
  "Unhealthy": "#dc2626",
  "Very Unhealthy": "#9333ea",
  "Hazardous": "#7f1d1d",
};
const SHORT = {
  "Good": "Good",
  "Moderate": "Moderate",
  "Unhealthy for Sensitive Groups": "Sensitive",
  "Unhealthy": "Unhealthy",
  "Very Unhealthy": "Very Unhealthy",
  "Hazardous": "Hazardous",
};

const $ = (id) => document.getElementById(id);

const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun",
                "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
// Forecast timestamps are naive city-local (IST) strings; parse components so a
// viewer in another timezone still sees Mumbai's clock, not their own.
const parts = (iso) => {
  const [d, t = "00:00"] = String(iso).split("T");
  const [, m, day] = d.split("-");
  return { day: Number(day), month: Number(m), time: t.slice(0, 5) };
};
const fmtTime = (iso) => parts(iso).time;
const fmtDay = (iso) => `${parts(iso).day} ${MONTHS[parts(iso).month - 1]}`;
const fmtTick = (iso) => `${fmtDay(iso)} ${fmtTime(iso)}`;

let FORECAST = null;
let METRICS = null;
let ACTIVE = null;
let chart = null;
let map = null;
const markers = {};

async function boot() {
  const [f, m] = await Promise.all([
    fetch("forecast.json").then((r) => r.json()),
    fetch("metrics.json").then((r) => r.json()),
  ]);
  FORECAST = f;
  METRICS = m;
  renderRail();
  renderPerformance();
  initMap();
  const wanted = new URLSearchParams(location.search).get("city");
  const names = Object.keys(FORECAST.cities);
  const match = names.find((n) => n.toLowerCase() === String(wanted).toLowerCase());
  selectCity(match || names[0]);
}

function renderRail() {
  const rail = $("cityList");
  rail.innerHTML = "";
  Object.entries(FORECAST.cities).forEach(([name, c]) => {
    const b = document.createElement("button");
    b.type = "button";
    b.dataset.city = name;
    b.innerHTML = `<span><span class="dot"></span> ${name}</span>
                   <span class="val">${c.current.aqi}</span>`;
    b.querySelector(".dot").style.background = CAT_COLOR[c.current.category];
    b.addEventListener("click", () => selectCity(name));
    rail.appendChild(b);
  });
}

function selectCity(name) {
  ACTIVE = name;
  const c = FORECAST.cities[name];
  document.querySelectorAll("#cityList button").forEach((b) =>
    b.setAttribute("aria-current", b.dataset.city === name ? "true" : "false"));

  $("heroCity").textContent = name;
  $("heroOrigin").textContent =
    `forecast origin ${fmtDay(c.origin)} ${fmtTime(c.origin)} IST · ${FORECAST.horizon_hours}h ahead`;
  $("heroAqi").textContent = c.current.aqi;
  $("heroAqi").style.color = CAT_COLOR[c.current.category];
  $("heroCat").textContent = c.current.category;
  $("heroCat").style.background = CAT_COLOR[c.current.category];

  $("cPm").textContent = c.current.pm2_5.toFixed(1);
  $("cPeak").textContent = c.peak_next_24h.pm2_5.toFixed(1);
  $("cPeakTime").textContent = `${fmtTime(c.peak_next_24h.time)} · ${SHORT[c.peak_next_24h.category]}`;
  $("cBest").textContent = fmtTime(c.best_window.from);
  $("cBestRange").textContent =
    `${fmtTime(c.best_window.from)}–${fmtTime(c.best_window.to)} · ${c.best_window.mean_pm2_5} µg/m³`;

  $("advLevel").textContent = c.advisory.forecast_level;
  $("advLevel").style.color = CAT_COLOR[c.advisory.forecast_level];
  $("advText").textContent = c.advisory.forecast_text;
  $("advForecast").innerHTML =
    `Peak in the next 24h: <b>${c.peak_next_24h.pm2_5} µg/m³ at ${fmtTime(c.peak_next_24h.time)}</b>` +
    ` (${c.peak_next_24h.category}).<br>` +
    `Quietest window: <b>${fmtTime(c.best_window.from)}–${fmtTime(c.best_window.to)}</b>` +
    ` at ${c.best_window.mean_pm2_5} µg/m³.`;

  updateMap(c);
  loadLive(name, c);
  drawChart(c);
}

async function loadLive(name, c) {
  $("cWx").textContent = "…";
  $("cWxDetail").textContent = "";
  try {
    const u = `https://api.open-meteo.com/v1/forecast?latitude=${c.lat}&longitude=${c.lon}` +
      `&current=temperature_2m,relative_humidity_2m,wind_speed_10m&timezone=Asia%2FKolkata`;
    const j = await fetch(u).then((r) => r.json());
    const cur = j.current || {};
    $("cWx").textContent = `${Math.round(cur.temperature_2m)}°C`;
    $("cWxDetail").textContent =
      `${Math.round(cur.relative_humidity_2m)}% RH · ${Math.round(cur.wind_speed_10m)} km/h wind`;
  } catch {
    $("cWx").textContent = "—";
    $("cWxDetail").textContent = "live weather unavailable";
  }
}

async function observedHistory(c) {
  try {
    const u = `https://air-quality-api.open-meteo.com/v1/air-quality?latitude=${c.lat}&longitude=${c.lon}` +
      `&past_days=3&hourly=pm2_5&timezone=Asia%2FKolkata`;
    const j = await fetch(u).then((r) => r.json());
    const t = j.hourly.time;
    const v = j.hourly.pm2_5;
    const cut = c.origin;
    return t.map((x, i) => ({ time: x, v: v[i] })).filter((p) => p.time <= cut && p.v != null);
  } catch {
    return [];
  }
}

async function drawChart(c) {
  const obs = await observedHistory(c);
  const labels = [...obs.map((p) => p.time), ...c.forecast.map((p) => p.time)].map(fmtTick);
  const joinIdx = obs.length - 1;

  const observed = [...obs.map((p) => p.v), ...c.forecast.map(() => null)];
  const fc = new Array(labels.length).fill(null);
  const up = new Array(labels.length).fill(null);
  const lo = new Array(labels.length).fill(null);

  if (joinIdx >= 0) {
    fc[joinIdx] = obs[joinIdx].v;
    up[joinIdx] = obs[joinIdx].v;
    lo[joinIdx] = obs[joinIdx].v;
  }
  c.forecast.forEach((p, i) => {
    const h = Math.min(48, Math.max(1, i + 1));
    const rmse = METRICS.horizons?.[String(h)]?.rmse ?? METRICS.h24.xgboost.rmse;
    const spread = 1.28 * rmse;
    const idx = (joinIdx >= 0 ? joinIdx : 0) + i + 1;
    fc[idx] = p.pm2_5;
    up[idx] = p.pm2_5 + spread;
    lo[idx] = Math.max(0, p.pm2_5 - spread);
  });

  $("chartHint").textContent =
    `band = ±1.28 × holdout RMSE for each horizon · model MAE ${METRICS.h24.xgboost.mae} µg/m³ at +24h`;

  if (chart) chart.destroy();
  chart = new Chart($("chart"), {
    type: "line",
    data: {
      labels,
      datasets: [
        {
          label: "Observed",
          data: observed,
          borderColor: "#0f172a",
          backgroundColor: "transparent",
          borderWidth: 2,
          pointRadius: 0,
          tension: 0.25,
          spanGaps: false,
        },
        {
          label: "Forecast",
          data: fc,
          borderColor: "#0f766e",
          borderDash: [5, 4],
          backgroundColor: "transparent",
          borderWidth: 2,
          pointRadius: 0,
          tension: 0.25,
          spanGaps: true,
        },
        {
          label: "Upper",
          data: up,
          borderWidth: 0,
          pointRadius: 0,
          backgroundColor: "rgba(15,118,110,0.10)",
          fill: false,
          tension: 0.25,
        },
        {
          label: "Lower",
          data: lo,
          borderWidth: 0,
          pointRadius: 0,
          backgroundColor: "rgba(15,118,110,0.10)",
          fill: "-1",
          tension: 0.25,
        },
      ],
    },
    options: {
      animation: false,
      normalized: true,
      responsive: true,
      maintainAspectRatio: false,
      interaction: { mode: "index", intersect: false },
      plugins: {
        legend: {
          labels: {
            boxWidth: 12,
            filter: (item) => item.text === "Observed" || item.text === "Forecast",
          },
        },
        tooltip: {
          callbacks: {
            label: (ctx) =>
              ctx.dataset.label === "Upper" || ctx.dataset.label === "Lower"
                ? null
                : `${ctx.dataset.label}: ${ctx.parsed.y?.toFixed(1)} µg/m³`,
          },
        },
      },
      scales: {
        x: {
          ticks: {
            maxTicksLimit: window.innerWidth < 700 ? 4 : 9,
            maxRotation: 0, color: "#64748b", font: { size: 10 },
          },
          grid: { display: false },
        },
        y: {
          beginAtZero: true,
          title: { display: true, text: "PM2.5 (µg/m³)", color: "#64748b", font: { size: 11 } },
          ticks: { color: "#64748b", font: { size: 10 } },
          grid: { color: "#eef2f6" },
        },
      },
    },
  });
}

function renderPerformance() {
  const m = METRICS;
  const rows = [
    ["XGBoost (48 direct models)", m.h24.xgboost.mae, m.h24.xgboost.rmse, true],
    ["Persistence", m.h24.baselines.persistence.mae, m.h24.baselines.persistence.rmse, false],
    ["Seasonal naive (weekly)", m.h24.baselines.seasonal_weekly.mae, m.h24.baselines.seasonal_weekly.rmse, false],
    ["24h rolling mean", m.h24.baselines.rolling24.mae, m.h24.baselines.rolling24.rmse, false],
  ];
  $("perfTable").innerHTML =
    `<thead><tr><th>+24h model</th><th>MAE</th><th>RMSE</th></tr></thead><tbody>` +
    rows.map(([n, mae, rmse, best]) =>
      `<tr class="${best ? "model" : ""}"><td>${n}</td><td>${mae}</td>
       <td class="${best ? "win" : ""}">${rmse}</td></tr>`).join("") +
    `</tbody>`;

  const top = (m.feature_importance_gain || []).slice(0, 5);
  const max = Math.max(...top.map((f) => f.gain), 1);
  $("impList").innerHTML = top.map((f) =>
    `<div class="row"><span>${f.feature.replace(/_/g, " ")}</span>
     <span class="bar"><i style="width:${(f.gain / max) * 100}%"></i></span></div>`).join("");
}

function initMap() {
  map = L.map("map", { scrollWheelZoom: false }).setView([19.3, 73.4], 8);
  L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", {
    attribution: "&copy; OpenStreetMap",
    maxZoom: 12,
  }).addTo(map);

  Object.entries(FORECAST.cities).forEach(([name, c]) => {
    const color = CAT_COLOR[c.current.category];
    markers[name] = L.circleMarker([c.lat, c.lon], {
      radius: 9, color: "#fff", weight: 2, fillColor: color, fillOpacity: 1,
    }).addTo(map).bindPopup(
      `<b>${name}</b><br>${c.current.pm2_5} µg/m³ · AQI ${c.current.aqi}<br>${c.current.category}`);
  });

}

function updateMap(c) {
  if (!map) return;
  map.setView([c.lat, c.lon], 9, { animate: true });
  const selected = $("heroCity").textContent;
  Object.entries(markers).forEach(([name, mk]) => {
    const on = name === selected;
    mk.setStyle({ radius: on ? 12 : 9, weight: on ? 3 : 2, color: on ? "#0b3b36" : "#fff" });
    if (on) mk.openPopup();
  });
}

boot().catch((e) => {
  console.error(e);
  $("heroOrigin").textContent = "could not load forecast.json or metrics.json";
});
