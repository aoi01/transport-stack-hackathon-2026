"""問題4: 地図のデモページ（docs/p4/index.html）が読む 1 つの JSON を、results/p4 の結果から作る。

python -m tsh.p4_demo → docs/p4/data.json（集計と路線の形だけ。行単位の元データは含まない）
python -m tsh.p4_demo patch → 今の docs/p4/data.json に、results/p4 だけから作れる項目（電池の 1 日、道幅の点検、
                               比較の利用者、計画の比べ）を足し直す（data/ が無くても動く）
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
        out["compare"] = compare_rows(pd.read_csv(cmp_path))
    from . import p4_uncovered as U
    if U.CELLS.exists():
        out["heat"] = heat_grid(pd.read_parquet(U.CELLS, columns=["layer", "pop", "x", "y"]))
    add_results(out)
    return out


COMPARE_COLS = ["strategy", "people_newly_served", "mean_wait_min", "mean_wait_riders_min",
                "riders_daily_total_mid", "all_range_ok"]


def compare_rows(cmp: pd.DataFrame) -> list[dict]:
    return cmp[[c for c in COMPARE_COLS if c in cmp.columns]].to_dict(orient="records")


# 要項の「カバーと本数のバランス」: 同じ 500 台・同じ制約（一方通行 6 m）で作った 2 つの計画。
# 出典: README「Coverage against waiting」、docs/p4_maxcov_oneway.md（30 分）、docs/p4_max_coverage.md（20 分）。
# 30 分の行は data.json の summary と同じ数（patch のときに summary から取り直す）。
PLANS = [
    {"plan": "20-minute floor", "stations": 54, "routes": 91, "people_newly_served": 789037,
     "mean_wait_min": 5.7, "riders_daily_total_mid": 27622},
    {"plan": "30-minute floor (ours)", "stations": None, "routes": None, "people_newly_served": None,
     "mean_wait_min": None, "riders_daily_total_mid": None},
]


def to_min(hhmm: str) -> int:
    h, m = str(hhmm).split(":")
    return int(h) * 60 + int(m)


def battery_profile(route: str, bus_day: pd.DataFrame, events: pd.DataFrame, deps: pd.DataFrame) -> dict | None:
    """路線でいちばん電池が減るバス 1 台の 1 日: [分, 残り km] の点。朝は車庫で満充電（range_km）で出て、
    充電のたびに km_before → km_after。最後は夜に車庫に着いたときの残り（km_left_at_depot_night）。"""
    b = bus_day[bus_day.route == route]
    if b.empty:
        return None
    r = b.sort_values("min_km_left_incl_depot").iloc[0]
    ev = events[(events.route == route) & (events.bus == r.bus)].sort_values("start")
    dp = deps[(deps.route == route) & (deps.bus == r.bus)]
    if dp.empty:
        return None
    first, last = min(map(to_min, dp.depart)), max(map(to_min, dp.depart))
    pts = [[first, float(r.range_km)]]
    for e in ev.itertuples():
        pts += [[to_min(e.start), float(e.km_before)], [to_min(e.end), float(e.km_after)]]
    end = max(last, pts[-1][0]) + 30                        # 最後の便のあと車庫へ（時刻はおおよそ）
    pts.append([end, float(r.km_left_at_depot_night)])
    return {"bus": int(r.bus), "range_km": float(r.range_km), "min_km_left": float(r.min_km_left_incl_depot),
            "charges": int(r.charges), "km_driven": float(r.km_driven_incl_depot), "points": pts}


def add_results(out: dict) -> dict:
    """results/p4 の結果だけから作れる項目を data.json（out）に足す。data/ は要らない。"""
    bus_day = pd.read_csv(RES / "feeder_bus_day.csv")
    events = pd.read_csv(RES / "feeder_charging_events.csv")
    deps = pd.read_csv(RES / "feeder_departures.csv")
    wpath = RES / "width_check" / "production_routes.csv"
    width = pd.read_csv(wpath).set_index("route") if wpath.exists() else None
    for f in out["routes"]["features"]:
        p = f["properties"]
        bat = battery_profile(p["route"], bus_day, events, deps)
        if bat:
            p["battery"] = bat
        if width is not None and p["route"] in width.index:
            w = width.loc[p["route"]]
            p["width_check"] = {"status": str(w.width_status),
                                "narrow_points": "" if pd.isna(w.narrow_point_ids) else str(w.narrow_point_ids),
                                "points": int(w.points_wide + w.points_borderline + w.points_narrow + w.points_not_visible)}
    spath = RES / "width_check" / "production_summary.json"
    if spath.exists():
        ws = json.loads(spath.read_text(encoding="utf-8"))
        out["width_check"] = {k: ws[k] for k in ("points_on_production_routes", "judgement_on_production_routes",
                                                  "routes_with_a_checked_point", "routes_with_narrow_spot",
                                                  "people_newly_served_on_flagged_routes",
                                                  "people_newly_served_on_flagged_routes_%",
                                                  "buses_on_flagged_routes")}
    summary = json.loads((RES / "feeder_summary.json").read_text(encoding="utf-8"))
    for k in ("riders_daily_total_mid", "riders_per_bus_mid", "routes_under_50_riders"):
        if k in summary:
            out["summary"][k] = summary[k]
    s = out["summary"]
    ours = {"plan": "30-minute floor (ours)", "stations": s["stations_with_routes"], "routes": s["routes"],
            "people_newly_served": s["people_newly_served"], "mean_wait_min": round(float(s["mean_wait_min"]) + 1e-9, 1),
            "riders_daily_total_mid": s.get("riders_daily_total_mid")}
    out["plans"] = [PLANS[0], ours]
    cmp_path = RES / "compare.csv"
    if cmp_path.exists():
        out["compare"] = compare_rows(pd.read_csv(cmp_path))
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
    if sys.argv[1:] == ["patch"]:
        data = add_results(json.loads(OUT.read_text(encoding="utf-8")))
    else:
        data = build()
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(f"{OUT}  {OUT.stat().st_size / 1024:.0f} KB, routes {len(data['routes']['features'])}, "
          f"stations {len(data['stations'])}")


if __name__ == "__main__":
    main()
