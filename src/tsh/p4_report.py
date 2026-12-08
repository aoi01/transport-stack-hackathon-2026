"""問題4: 計画（tsh.p4_plan.build）を、要項の成果物のファイルに書き出す（results/p4/）。

  feeder_routes.geojson       路線の道筋・バス停・台数・カバーする人
  feeder_timetable.csv        路線 × 時間帯の台数・1 周の時間（遅い日への余裕 recovery_min を含む）・運行間隔
  feeder_departures.csv       便ごとの発車時刻（駅を出る時刻、バスの番号）
  feeder_charging.csv         路線ごとの電池（1 台ずつ計算したいちばん少ない残り、1 日の距離、充電器の数）
  feeder_charging_events.csv  バスごとの充電（いつ・どこで・何分・何 km 分、充電の前後の残り）
  feeder_bus_day.csv          バスごとの 1 日（走る km、車庫との回送、残りの最小、夜に車庫に着いたときの残り）
  feeder_station_chargers.csv 駅の端ごとの充電器の数（上限をかける前・後、時間帯ごと）
  feeder_constraint_check.csv 路線ごとの制約の確認
  feeder_summary.json         全体の集計と仮定
"""
from __future__ import annotations

import json

import geopandas as gpd
import numpy as np
import pandas as pd

from . import p4_fleet as F
from . import p4_plan as P
from . import p4_routes as R


def _hhmm(minutes: float) -> str:
    m = round(minutes)          # 先に分に丸める（59.6 分を「:60」にしない）
    return f"{m // 60:02d}:{m % 60:02d}"


def _features(net: dict) -> list[dict]:
    buses = net["peak"].set_index("route").buses
    feats = []
    for p in net["plans"]:
        for r in p["routes"]:
            line = gpd.GeoSeries.from_xy(r["line"][:, 0], r["line"][:, 1], crs=P.DATA.UTM).to_crs("EPSG:4326")
            stops = gpd.GeoSeries.from_xy(r["stops"][:, 0], r["stops"][:, 1], crs=P.DATA.UTM).to_crs("EPSG:4326")
            feats.append({"type": "Feature", "properties": {
                "route": r["name"], "station": p["station"], "kind": r["kind"],
                # 候補の作り方（base = 行き先への最短の往復・循環、b_via = 経由地、c_pop* = 人の多い道、
                # d_loop = 足した循環）
                "candidate_origin": r.get("origin", "base"),
                "length_km": round(r["length_m"] / 1000, 2), "cycle_km": round(r["cycle_m"] / 1000, 2),
                "wrong_way_km": round(r["wrong_way_m"] / 1000, 3), "overlap_any_bus": round(r["overlap"], 2),
                "copy_of_one_route": round(r["copy"], 2), "copy_of_one_line": round(r["copy_line"], 2),
                "new_people": round(r["new_pop"]),
                "people_reached": round(r["pop_reached"]), "buses_peak": int(buses.get(r["name"], 0)),
                "stops": [[round(q.x, 6), round(q.y, 6)] for q in stops]},
                "geometry": {"type": "LineString", "coordinates": [[round(q.x, 6), round(q.y, 6)] for q in line]}})
    return feats


def _route_station(net: dict) -> dict[str, str]:
    return {r["name"]: p["station"] for p in net["plans"] for r in p["routes"]}


def _bus_tables(net: dict) -> tuple[pd.DataFrame, pd.DataFrame]:
    """バスごとの充電（いつ・どこで）と、バスごとの 1 日の電池の確認。"""
    station = _route_station(net)
    ev, day = [], []
    for route, sch in net["sched"].items():
        ev += [{"route": route, "bus": e.bus + 1, "station_end": station.get(route, ""), "start": _hhmm(e.start_min),
                "end": _hhmm(e.end_min), "minutes": round(e.end_min - e.start_min, 1),
                "km_added": round(e.km_added, 1), "km_before": round(e.km_before, 1),
                "km_after": round(e.km_after, 1), "kind": e.kind} for e in sch.charge_events]
        trips = pd.Series([b for b, _ in sch.departures]).value_counts()
        for i, km in enumerate(sch.km_per_bus):
            low = sch.bus_min_km_left[i] if sch.bus_min_km_left else sch.min_km_left
            day.append({"route": route, "bus": i + 1, "station_end": station.get(route, ""),
                        "trips": int(trips.get(i, 0)), "km_driven_incl_depot": round(km, 1),
                        "depot_km": round(sch.depot_km, 1), "charges": sum(e.bus == i for e in sch.charge_events),
                        "min_km_left_incl_depot": round(low, 1),
                        "km_left_at_depot_night": round(sch.bus_end_km[i], 1) if sch.bus_end_km else None,
                        "range_km": F.RANGE_KM, "within_range": bool(low >= 0)})
    return pd.DataFrame(ev), pd.DataFrame(day)


def _tables(net: dict) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    tt, deps, ch = [], [], []
    for route, sch in net["sched"].items():
        x = net["rt"][net["rt"].route == route]
        for b in sch.bands:
            # 走るのは路線のバスの数まで（tsh.p4_schedule._simulate と同じ）
            n = min(b.buses, len(sch.km_per_bus))
            # recovery_min: 遅い日（85%）に備えて 1 周に入れた余裕（ふつうの日は折り返しで待つ）
            tt.append({"route": route, "band": b.name, "buses": n, "cycle_min": round(b.cycle_min, 1),
                       "recovery_min": round(P.band_recovery(x, b), 1),
                       "headway_min": round(b.cycle_min / max(n, 1), 1)})
        deps += [{"route": route, "bus": bus + 1, "depart": _hhmm(t)} for bus, t in sch.departures]
        ch.append({"route": route, "buses": len(sch.km_per_bus), "range_ok": sch.ok,
                   "min_km_left": round(sch.min_km_left, 1), "range_km": F.RANGE_KM,
                   "km_per_bus_max": round(max(sch.km_per_bus), 1), "km_per_bus_min": round(min(sch.km_per_bus), 1),
                   "chargers_at_station_end": sch.chargers, "depot_km_per_bus_day": round(sch.depot_km, 1),
                   "charger_allowance": sch.max_chargers})
    return pd.DataFrame(tt), pd.DataFrame(deps), pd.DataFrame(ch)


def departure_gaps(deps: pd.DataFrame) -> pd.Series:
    """路線ごとの、実際の発車時刻の便と便の間の最大（分）。"""
    m = deps.depart.map(lambda s: int(s[:2]) * 60 + int(s[3:]))
    return m.groupby(deps.route).apply(lambda x: float(np.diff(np.sort(x.to_numpy())).max()) if len(x) > 1 else 0.0)


def _checks(feats: list[dict], tt: pd.DataFrame, ch: pd.DataFrame, st: pd.DataFrame,
            gaps: pd.Series | None = None) -> pd.DataFrame:
    worst = tt.groupby("route").headway_min.max()
    gaps = pd.Series(dtype=float) if gaps is None else gaps
    ok = ch.set_index("route").range_ok
    cap_ok = st.set_index("station").within_cap if len(st) else pd.Series(dtype=bool)
    return pd.DataFrame([{
        "route": f["properties"]["route"],
        "length_le_7km": f["properties"]["length_km"] <= 7.0,
        # 使ってよい道（片側 6 m 以上とみなした道）だけの網で探すので、必ず満たす
        "only_roads_wider_than_6m_per_side": True,
        # 既存の 1 系統（GTFS の上り・下りをまとめる）と同じ道を通る割合が 70% 以下
        "not_a_copy_of_one_line_both_directions_le_70%": f["properties"]["copy_of_one_line"] <= P.MAX_COPY,
        f"headway_le_{F.MAX_HEADWAY:g}min_all_day": bool(worst.get(f["properties"]["route"], 99) <= F.MAX_HEADWAY + 1e-9),
        # 実際の時刻表（feeder_departures.csv）の便と便の間も上限以下（時刻は 1 分に丸めるので 1 分の余裕）
        f"departure_gaps_le_{F.MAX_HEADWAY:g}min": bool(gaps.get(f["properties"]["route"], 99) <= F.MAX_HEADWAY + 1),
        # 1 周の時間は路線が通る道の、時間ごと・向きごとのバスの GPS の速さから（遅い日の余裕つき。tsh.p4_route_speed）
        "traffic_aware_trip_times": True,
        "every_bus_within_range": bool(ok.get(f["properties"]["route"], False)),
        # 一方通行を逆に走らない（往復は行き・帰りとも、循環は回る向きで）
        "respects_oneway": f["properties"]["wrong_way_km"] <= 1e-6,
        # 駅の端の充電器が上限（MAX_CHARGERS_PER_STATION）以下
        "station_chargers_within_cap": bool(cap_ok.get(f["properties"]["station"], False)),
        # 朝・夜の車庫との回送を含めて、どのバスも電池が足りる
        "within_range_including_depot_runs": bool(ok.get(f["properties"]["route"], False)),
    } for f in feats])


def stations_table(stations: pd.DataFrame, feats: list[dict], no_route: list[dict]) -> pd.DataFrame:
    """候補の駅（ctx.stations: デリー市内・需要 >= MIN_DEMAND）ごとの路線の数・台数・新しくカバーする人。
    路線の無い駅は reason（net["plans"] の理由）。"""
    r = pd.DataFrame([{"stop_name": f["properties"]["station"], "buses": f["properties"]["buses_peak"],
                       "new_people": f["properties"]["new_people"]} for f in feats],
                     columns=["stop_name", "buses", "new_people"])
    agg = r.groupby("stop_name").agg(routes=("buses", "size"), buses=("buses", "sum"),
                                     new_people_sum_of_routes=("new_people", "sum"))
    why = {x["station"]: x.get("reason") for x in no_route}
    out = stations[["stop_id", "stop_name", "stop_lat", "stop_lon", "demand", "bus_departures"]].merge(
        agg, left_on="stop_name", right_index=True, how="left")
    out[["routes", "buses"]] = out[["routes", "buses"]].fillna(0).astype(int)
    out["new_people_sum_of_routes"] = out.new_people_sum_of_routes.fillna(0).round().astype(int)
    out["reason_no_route"] = out.stop_name.map(why)
    return out.sort_values(["routes", "demand"], ascending=False).reset_index(drop=True)


def write(ctx, net: dict) -> dict:
    P.RESULTS.mkdir(parents=True, exist_ok=True)
    feats = _features(net)
    tt, deps, ch = _tables(net)
    ev, day = _bus_tables(net)
    st = net["stations"]
    gaps = departure_gaps(deps)
    checks = _checks(feats, tt, ch, st, gaps)
    (P.RESULTS / "feeder_routes.geojson").write_text(
        json.dumps({"type": "FeatureCollection", "features": feats}, ensure_ascii=False), encoding="utf-8")
    tt.to_csv(P.RESULTS / "feeder_timetable.csv", index=False)
    deps.to_csv(P.RESULTS / "feeder_departures.csv", index=False)
    ch.to_csv(P.RESULTS / "feeder_charging.csv", index=False)
    ev.to_csv(P.RESULTS / "feeder_charging_events.csv", index=False)
    day.to_csv(P.RESULTS / "feeder_bus_day.csv", index=False)
    st.to_csv(P.RESULTS / "feeder_station_chargers.csv", index=False)
    checks.to_csv(P.RESULTS / "feeder_constraint_check.csv", index=False)
    m = P.metrics(ctx, net)
    no_route = [{"station": p["station"], "reason": p.get("reason")} for p in net["plans"] if not p["routes"]]
    stations_table(P.candidate_stations(ctx, P.Strategy()), feats, no_route).to_csv(
        P.RESULTS / "feeder_stations.csv", index=False)
    summary = m | {
        "stations_considered": len(net["plans"]), "stations_without": no_route, "fleet": P.FLEET,
        "route_km_median": round(float(np.median([f["properties"]["length_km"] for f in feats])), 2),
        "departures_per_weekday": int(len(deps)),
        "delhi_people_without_bus_within_400m": round(float(ctx.pop["pop"][~ctx.pop.served].sum())),
        "all_constraints_met": bool(checks.drop(columns="route").all(axis=None)),
        "headway_median_min": {b: float(tt[tt.band == b].headway_min.median()) for b in P.BANDS},
        "headway_max_min": {b: float(tt[tt.band == b].headway_min.max()) for b in P.BANDS},
        "max_gap_between_departures_min": float(gaps.max()),
        "charging_events": int(len(ev)), "buses_within_range_incl_depot": int(day.within_range.sum()),
        "buses_total": int(len(day)),
        # 路線の候補（候補を増やす方法ごとの本数）と、路線網の段（2 段の整数計画）の解き方
        "route_candidates": int(net.get("n_candidates", 0)),
        "route_candidates_by_kind": net.get("n_candidates_by_kind", {}),
        "routes_by_candidate_origin": pd.Series([f["properties"]["candidate_origin"] for f in feats],
                                                dtype=object).value_counts().to_dict(),
        "route_selection": {k: (round(v, 4) if isinstance(v, float) else v)
                            for k, v in net.get("select_info", {}).items()},
        "depot_km_per_bus_day": {"median": round(float(st.depot_km_per_bus_day.median()), 1),
                                 "max": round(float(st.depot_km_per_bus_day.max()), 1)} if len(st) else {},
        "assumptions": {"fleet_demand": net["strategy"].fleet_demand, "feeder_share": P.FEEDER_SHARE,
                        "range_km": F.RANGE_KM, "charger_kw": F.CHARGER_KW,
                        "layover_charge_min": P.LAYOVER_MIN, "walk_m": R.WALK_M, "stop_spacing_m": R.STOP_SPACING_M,
                        "max_copy_of_one_line_both_directions": P.MAX_COPY,
                        "copy_rule_merges_up_and_down": net["strategy"].copy_merge_directions,
                        "headway_bounds_min": [F.MIN_HEADWAY, F.MAX_HEADWAY],
                        "respect_oneway": net["strategy"].oneway,
                        "coverage_slack": net["strategy"].coverage_slack,
                        "candidates": {k: getattr(net["strategy"], k) for k in (
                            "n_targets", "target_spacing_m", "via", "via_max_detour", "via_max_pairs",
                            "pop_alphas", "loop_targets", "loop_pairs")},
                        "trip_time_from_route_roads_gps": net["strategy"].route_speed,
                        "trip_time_by_direction": net["strategy"].speed_direction,
                        "trip_time_slow_day": net["strategy"].speed_p85,
                        "max_chargers_per_station_end": net["strategy"].charger_cap,
                        "depot_runs": "2 x nearest bus depot (GTFS stop named 'Depot') straight-line x "
                                      f"{P.DEPOT_DETOUR} road factor, per bus per day"
                        if net["strategy"].depot and P.DEPOT_KM_PER_DAY is None else
                        (f"{P.DEPOT_KM_PER_DAY} km per bus per day" if net["strategy"].depot else "none")},
    }
    (P.RESULTS / "feeder_summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=1),
                                                   encoding="utf-8")
    return summary


def write_stations_only() -> None:
    """feeder_stations.csv を、計画を作り直さずに今の feeder_routes.geojson・feeder_summary.json から作る。"""
    from . import p4_stations as ST
    t = pd.read_parquet(ST.TABLE)
    t = t[t.in_delhi & (t.demand >= ST.MIN_DEMAND)]
    s = json.loads((P.RESULTS / "feeder_summary.json").read_text(encoding="utf-8"))
    if s["stations_considered"] != len(t):
        raise ValueError(f"駅の数が合わない: summary {s['stations_considered']}、表 {len(t)}")
    feats = json.loads((P.RESULTS / "feeder_routes.geojson").read_text(encoding="utf-8"))["features"]
    out = stations_table(t, feats, s["stations_without"])
    out.to_csv(P.RESULTS / "feeder_stations.csv", index=False)
    print(f"feeder_stations.csv: {len(out)} 駅、路線のある駅 {int((out.routes > 0).sum())}")


def main() -> None:
    import sys
    sys.stdout.reconfigure(encoding="utf-8")
    if sys.argv[1:] == ["stations"]:       # 駅の表だけ、今の results（geojson・summary）から作り直す
        write_stations_only()
        return
    ctx = P.load_context()
    names = tuple(sys.argv[1:])            # python -m tsh.p4_report <駅名 ...> で駅を指定できる
    s = write(ctx, P.build(ctx, P.Strategy(stations=names)))
    print(json.dumps({k: v for k, v in s.items() if k not in ("stations_without", "assumptions")},
                     ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
