"""Fill docs/report.html with real numbers from metrics.json, then print-ready HTML.

Guarantees the report cannot drift from the model output: every metric in the PDF
is copied from the same JSON the dashboard reads at runtime.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent
TOP = ROOT.parent
DOCS = TOP / "docs"


def main() -> int:
    m = json.loads((ROOT / "metrics.json").read_text(encoding="utf-8"))
    h24 = m["h24"]
    b = h24["baselines"]

    values = {
        "__HOLD_START__": m["holdout_span"][0],
        "__HOLD_END__": m["holdout_span"][1],
        "__ROWS__": f"{m['rows_total']:,}",
        "__MAE__": str(h24["xgboost"]["mae"]),
        "__RMSE__": str(h24["xgboost"]["rmse"]),
        "__PERSIST_MAE__": str(b["persistence"]["mae"]),
        "__PERSIST_RMSE__": str(b["persistence"]["rmse"]),
        "__SEASONAL_MAE__": str(b["seasonal_weekly"]["mae"]),
        "__SEASONAL_RMSE__": str(b["seasonal_weekly"]["rmse"]),
        "__ROLLING_MAE__": str(b["rolling24"]["mae"]),
        "__ROLLING_RMSE__": str(b["rolling24"]["rmse"]),
        "__N_TEST__": f"{h24['n']:,}",
        "__SKILL__": str(h24["skill_vs_persistence_pct"]),
    }

    city_keys = {"Delhi": "DELHI", "Mumbai": "MUMBAI", "Thane": "THANE",
                 "Navi Mumbai": "NAVI", "Pune": "PUNE"}
    for city, key in city_keys.items():
        row = m["by_city_h24"][city]
        values[f"__{key}_XGB__"] = str(row["xgboost_mae"])
        values[f"__{key}_PERS__"] = str(row["persistence_mae"])
        values[f"__{key}_SKILL__"] = str(round(100 * (1 - row["xgboost_mae"] / row["persistence_mae"]), 1))

    html = (DOCS / "report.html").read_text(encoding="utf-8")
    missing = [k for k in values if k in html]
    for key, val in values.items():
        html = html.replace(key, val)

    # Catch any placeholder-shaped token, including a typo not present in `values`.
    left = sorted(set(re.findall(r"__[A-Z][A-Z0-9_]*__", html)))
    if left:
        raise SystemExit(f"unreplaced placeholders: {left}")

    (DOCS / "report_final.html").write_text(html, encoding="utf-8")
    print(f"filled {len(missing)} placeholders -> docs/report_final.html")
    for k in missing:
        print(f"  {k} = {values[k]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
