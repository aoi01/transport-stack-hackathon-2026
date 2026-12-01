"""問題4: 地図のデモページ（docs/p4/index.html）が読む 1 つの JSON を、results/p4 の結果から作る。

python -m tsh.p4_demo → docs/p4/data.json（集計と路線の形だけ。行単位の元データは含まない）
"""
from __future__ import annotations

import json
import re
import sys

import pandas as pd

from . import common as C

RES = C.RESULTS / "p4"
OUT = C.ROOT / "docs" / "p4" / "data.json"
BAND_ORDER = ["early 6-8", "am peak 8-11", "midday 11-16", "pm peak 16-20", "evening 20-22"]


def reason_en(text: str | None) -> str:
    """路線を作れなかった理由を英語に（ページは英語）。"""
    if not text:
        return ""
    m = re.search(r"最寄り (\d+) m", text)
    if "以内に無い" in text:
        return f"No road wide enough within 300 m of the station (nearest {m.group(1)} m)" if m else \
            "No road wide enough near the station"
    if "以上先に行けない" in text:
        return "Wide roads around the station are cut off: no route of 1.5 km or more"
    if "台数" in text:
        return "Did not fit in the 500-bus fleet (few new people reached per bus)"
    if "なぞらず" in text:
        return "Every candidate copied an existing bus route or reached nobody new"
    return text


def build() -> dict:
    routes = json.loads((RES / "feeder_routes.geojson").read_text(encoding="utf-8"))
    tt = pd.read_csv(RES / "feeder_timetable.csv")
    ch = pd.read_csv(RES / "feeder_charging.csv").set_index("route")
    summary = json.loads((RES / "feeder_summary.json").read_text(encoding="utf-8"))
    stations = pd.read_csv(RES / "stations_selected.csv")
    without = {x["station"]: reason_en(x.get("reason")) for x in summary["stations_without"]}
    for f in routes["features"]:
        p = f["properties"]
        t = tt[tt.route == p["route"]].set_index("band")
        p["headways"] = [{"band": b, "buses": int(t.loc[b, "buses"]),
                          "headway_min": round(float(t.loc[b, "headway_min"]), 1)}
                         for b in BAND_ORDER if b in t.index]
        if p["route"] in ch.index:
            c = ch.loc[p["route"]]
            p["charging"] = {"daily_km_per_bus": float(c.daily_km_per_bus), "needs_charge": bool(c.needs_charge),
                             "start": None if pd.isna(c.charge_start) else str(c.charge_start),
                             "minutes": float(c.charge_min), "chargers": int(c.chargers)}
    st = [{"name": r.stop_name, "lat": r.stop_lat, "lon": r.stop_lon, "demand": round(float(r.demand)),
           "bus_departures": int(r.bus_departures), "routes": sum(f["properties"]["station"] == r.stop_name
                                                                   for f in routes["features"]),
           "reason": without.get(r.stop_name, "")} for r in stations.itertuples()]
    keep = ["stations", "stations_with_routes", "routes", "buses_peak", "fleet", "route_km_median",
            "people_within_400m_of_feeder_stop", "people_newly_served", "delhi_people_without_bus_within_400m",
            "share_of_unserved_now_served_%", "all_constraints_met", "buses_needing_midday_charge",
            "chargers_total", "headway_peak_median_min", "headway_midday_median_min", "assumptions"]
    return {"summary": {k: summary[k] for k in keep if k in summary}, "stations": st, "routes": routes}


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    data = build()
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(f"{OUT}  {OUT.stat().st_size / 1024:.0f} KB, routes {len(data['routes']['features'])}, "
          f"stations {len(data['stations'])}")


if __name__ == "__main__":
    main()
