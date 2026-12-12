"""デモの「採算」タブ用の docs/jp/finance.js（results/jp の finance_* の表から。計算はしない）。

  python -m tsh.jp_finance_demo   （PYTHONPATH=src。先に python -m tsh.jp_finance）
"""
from __future__ import annotations

import json

import pandas as pd

from . import jp_data as D

RES = D.ROOT / "results" / "jp"
OUT = D.ROOT / "docs" / "jp" / "finance.js"


def _r(x, n=3):
    return None if pd.isna(x) else round(float(x), n)


def build(res=RES) -> dict:
    sc = pd.read_csv(res / "finance_scenarios.csv")
    steps = [{"step": int(r.step), "name": r.scenario, "cost": _r(r.cost_oku), "revenue": _r(r.revenue_oku),
              "ratio": _r(r.ratio, 4), "deficit": _r(r.deficit_oku), "riders": _r(r.riders_day, 0),
              "deficit_per_ride": _r(r.deficit_per_ride, 0), "covered": _r(r.covered, 0),
              "covered_taxi": _r(r.covered_taxi, 0), "blank": _r(r.covered_blank, 0),
              "blank_taxi": _r(r.covered_blank_taxi, 0), "drivers": _r(r.drivers, 1), "ev": int(r.ev_buses),
              "drt": int(r.drt_vehicles), "note": "" if pd.isna(r.note) else r.note} for r in sc.itertuples()]
    need = pd.read_csv(res / "finance_needed.csv")
    needed = [{"vehicle": r.vehicle, "target": r.target, "ratio": _r(r.ratio, 3), "riders": _r(r.riders_per_day, 0)}
              for r in need.itertuples()]
    se = pd.read_csv(res / "finance_sensitivity.csv")
    sens = [{"case": r.case, "step": int(r.step), "ratio": _r(r.ratio, 4), "deficit": _r(r.deficit_oku)}
            for r in se.itertuples()]
    rt = pd.read_csv(res / "finance_routes.csv").drop_duplicates("route")
    routes = [{"route": r.route, "station": r.station, "kind": r.kind, "buses": int(r.buses),
               "riders": _r(r.riders_mid, 0), "cost": _r(r.cost_oku), "revenue": _r(r.revenue_oku),
               "ratio": _r(r.ratio, 4), "mode": r.mode, "blank": int(r.covered_blank)} for r in rt.itertuples()]
    pa = pd.read_csv(res / "finance_params.csv")
    params = [{"label": r.label, "value": r.value, "low": r.low, "high": r.high, "unit": r.unit, "kind": r.kind,
               "source": "" if pd.isna(r.source) else r.source} for r in pa.itertuples()]
    s = json.loads((res / "finance_summary.json").read_text(encoding="utf-8"))
    return {"steps": steps, "needed": needed, "sensitivity": sens, "routes": routes, "params": params,
            "subsidies": s["subsidies_step4"], "city": s["city_compare"], "thresholds": s["thresholds"],
            "modes": s["modes_step4"]}


def write(out=OUT, res=RES) -> None:
    data = build(res)
    out.write_text("window.JP_FINANCE = " + json.dumps(data, ensure_ascii=False, separators=(",", ":")) + ";\n",
                   encoding="utf-8")


if __name__ == "__main__":
    write()
