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
    deps = pd.read_csv(RES / "feeder_departures.csv").groupby("route").depart.agg(["min", "max", "size"])
    summary = json.loads((RES / "feeder_summary.json").read_text(encoding="utf-8"))
    # 候補にした駅（デリー市内・需要 ST.MIN_DEMAND 以上（この版は > 0）。tsh.p4_plan.load_context と同じ条件）
    from . import p4_stations as ST
    t = pd.read_parquet(ST.TABLE)
    stations = t[t.in_delhi & (t.demand >= ST.MIN_DEMAND)]
    without = {x["station"]: reason_en(x.get("reason")) for x in summary["stations_without"]}
    for f in routes["features"]:
        p = f["properties"]
        t = tt[tt.route == p["route"]].set_index("band")
        p["headways"] = [{"band": b, "buses": int(t.loc[b, "buses"]),
                          "headway_min": round(float(t.loc[b, "headway_min"]), 1)}
                         for b in BAND_ORDER if b in t.index]
        if p["route"] in ch.index:
            c = ch.loc[p["route"]]
            p["charging"] = {"km_per_bus_max": float(c.km_per_bus_max), "min_km_left": float(c.min_km_left),
                             "range_km": float(c.range_km), "range_ok": bool(c.range_ok),
                             "chargers": int(c.chargers_at_station_end),
                             "depot_km": float(c.get("depot_km_per_bus_day", 0.0))}
        if p["route"] in deps.index:
            d = deps.loc[p["route"]]
            p["service"] = {"first": str(d["min"]), "last": str(d["max"]), "departures": int(d["size"])}
    st = [{"name": r.stop_name, "lat": r.stop_lat, "lon": r.stop_lon, "demand": round(float(r.demand)),
           "bus_departures": int(r.bus_departures), "routes": sum(f["properties"]["station"] == r.stop_name
                                                                   for f in routes["features"]),
           "reason": without.get(r.stop_name, "")} for r in stations.itertuples()]
    keep = ["stations_considered", "stations_with_routes", "routes", "loops", "buses_peak", "fleet",
            "route_km_median", "people_within_400m_of_feeder_stop", "people_newly_served",
            "delhi_people_without_bus_within_400m", "share_of_unserved_now_served_%", "all_constraints_met",
            "mean_wait_min", "mean_wait_riders_min", "chargers_total", "chargers_max_per_station", "min_km_left_incl_depot",
            "route_km_driven_against_oneway_%", "departures_per_weekday", "headway_median_min", "assumptions"]
    out = {"summary": {k: summary[k] for k in keep if k in summary}, "stations": st, "routes": routes}
    cmp_path = RES / "compare.csv"
    if cmp_path.exists():
        out["compare"] = pd.read_csv(cmp_path)[["strategy", "people_newly_served", "mean_wait_min",
                                                "mean_wait_riders_min", "all_range_ok"]].to_dict(orient="records")
    from . import p4_uncovered as U
    if U.CELLS.exists():
        out["heat"] = heat_grid(pd.read_parquet(U.CELLS, columns=["layer", "pop", "x", "y"]))
    return out


GRID_M = 500     # ヒートマップのマスの一辺（m）。100 m のマスをまとめる（データを小さく、点の場所をぼかす）


def heat_grid(cells: pd.DataFrame, size_m: float = GRID_M) -> dict:
    """カバーできていない人の理由のマス（tsh.p4_uncovered の uncovered_cells: layer, pop, x, y（UTM））を
    size_m のマスにまとめる。行: [緯度, 経度, 今バス停から 400 m より遠い人, 人数のいちばん多い段の番号]。
    段の番号は layers の並び（0 = 今の計画でカバー）。"""
    from pyproj import Transformer

    from . import p4_data as DATA
    from . import p4_uncovered as U
    if size_m <= 0:
        raise ValueError("size_m は正")
    d = cells[cells["pop"] > 0].assign(gx=lambda x: (x.x // size_m).astype(int),
                                       gy=lambda x: (x.y // size_m).astype(int))
    piv = d.pivot_table(index=["gx", "gy"], columns="layer", values="pop", aggfunc="sum", fill_value=0.0)
    piv = piv.reindex(columns=list(U.LAYERS), fill_value=0.0)
    tot = piv.sum(axis=1)
    keep = (tot >= 1).to_numpy()
    piv, tot = piv[keep], tot[keep]
    gx = piv.index.get_level_values("gx").to_numpy()
    gy = piv.index.get_level_values("gy").to_numpy()
    lon, lat = Transformer.from_crs(DATA.UTM, "EPSG:4326", always_xy=True).transform((gx + 0.5) * size_m,
                                                                                    (gy + 0.5) * size_m)
    dom = piv.to_numpy().argmax(axis=1)
    rows = [[round(float(a), 5), round(float(b), 5), round(float(c)), int(k)]
            for a, b, c, k in zip(lat, lon, tot.to_numpy(), dom, strict=True)]
    return {"size_m": size_m, "layers": [U.LABELS[n] for n in U.LAYERS], "cells": rows}


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    data = build()
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(f"{OUT}  {OUT.stat().st_size / 1024:.0f} KB, routes {len(data['routes']['features'])}, "
          f"stations {len(data['stations'])}")


if __name__ == "__main__":
    main()
