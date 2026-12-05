"""問題4: 所要時間の求め方（tsh.p4_route_speed）を比べる。python -m tsh.p4_route_speed_compare [案の名前 ...]

案ごとに計画を作り（tsh.p4_plan.build）、指標と候補の路線の 18 時の 1 周の時間を
results/p4/route_speed/variants/<案>.json・cand_peak_<案>.csv に書く。引数なしなら全部の案。
python -m tsh.p4_route_speed_compare routes で、本番の案で選んだ路線を各案の求め方で数え直す（同じ路線で比べる）。
python -m tsh.p4_route_speed_compare summary で、それらと本番の数字を results/p4/route_speed/summary.json にまとめる。
"""
from __future__ import annotations

import json
import sys

import numpy as np
import pandas as pd

from . import p4_plan as P
from . import p4_report as REP

OUT = P.RESULTS / "route_speed"
# 案の比較は main（fa1a34d）の設定（前の候補・カバーの最大だけ）で測った実験の記録（variants/*.json）。
# 2026-12-06 からの本番は候補 a80 + b + c + d・2 段の整数計画（tsh.p4_plan.Strategy の既定）なので、ここでは
# 所要時間以外を main の設定に固定して、記録を作り直せるようにしておく
_MAIN = {"coverage_slack": 0.0, **P.CANDIDATES_OFF}
VARIANTS = {
    "station_avg": P.Strategy(route_speed=False, speed_direction=False, speed_p85="off", **_MAIN),   # 前の版
    "route_roads": P.Strategy(route_speed=True, speed_direction=False, speed_p85="off", **_MAIN),    # 1
    "route_roads_dir": P.Strategy(route_speed=True, speed_direction=True, speed_p85="off", **_MAIN),  # 1 + 3
    "route_roads_p85_run": P.Strategy(route_speed=True, speed_direction=False, speed_p85="run", **_MAIN),  # 1 + 2
    "route_roads_p85_buffer": P.Strategy(route_speed=True, speed_direction=False, speed_p85="buffer", **_MAIN),
    "route_roads_dir_p85_buffer": P.Strategy(route_speed=True, speed_direction=True, speed_p85="buffer", **_MAIN),
}
# main（fa1a34d）の本番の数字（results/p4/feeder_summary.json）
PRODUCTION = {"people_newly_served": 731121, "routes": 91, "stations_with_routes": 53, "mean_wait_min": 5.82,
              "mean_wait_riders_min": 3.69, "mean_wait_newly_served_min": 6.21, "departures_per_weekday": 7833,
              "chargers_total": 118, "min_km_left_incl_depot": 26.6}
KEYS = ["people_newly_served", "routes", "loops", "stations_with_routes", "buses_peak", "mean_wait_min",
        "mean_wait_riders_min", "mean_wait_newly_served_min", "departures_per_weekday", "chargers_total",
        "chargers_max_per_station", "min_km_left_incl_depot", "all_range_ok", "all_constraints_met",
        "riders_daily_total_mid", "floor_buses", "demand_buses"]


def _dist(x: pd.Series) -> dict:
    q = x.quantile([0.1, 0.25, 0.5, 0.75, 0.9])
    return {"n": int(len(x)), "mean": round(float(x.mean()), 1), **{f"p{int(k * 100)}": round(float(v), 1)
                                                                        for k, v in q.items()},
            "min": round(float(x.min()), 1), "max": round(float(x.max()), 1)}


def evaluate(ctx, name: str, s: P.Strategy) -> dict:
    net = P.build(ctx, s)
    feats = REP._features(net)
    tt, deps, ch = REP._tables(net)
    checks = REP._checks(feats, tt, ch, net["stations"])
    m = P.metrics(ctx, net)
    peak = net["rt"][net["rt"].hour == P.PEAK_HOUR].set_index("route")
    chosen = peak.assign(buses=net["peak"].set_index("route").buses)
    w = chosen.cycle_km
    out = {k: m.get(k) for k in KEYS if k in m} | {
        "variant": name, "strategy": {"route_speed": s.route_speed, "speed_direction": s.speed_direction,
                                      "speed_p85": s.speed_p85},
        "departures_per_weekday": int(len(deps)),
        "all_constraints_met": bool(checks.drop(columns="route").all(axis=None)),
        "chosen_cycle_min_18h": _dist(chosen.cycle_min),
        "chosen_speed_kmh_18h": _dist(chosen.cycle_km / chosen.run_min * 60),
        "chosen_gps_share_by_km_18h": round(float((chosen.gps_share * w).sum() / w.sum()), 3),
        "candidates_cycle_min_18h": _dist(net["candidates_peak"].cycle_min),
    }
    if s.route_speed and s.speed_p85 != "off":
        out["p85_route_vs_sum_of_links_18h"] = p85_compare(ctx, net, s)
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "variants").mkdir(exist_ok=True)
    net["candidates_peak"].to_csv(OUT / f"cand_peak_{name}.csv", index=False)
    chosen.reset_index()[["route", "station", "kind", "cycle_km", "run_min", "buffer_min", "cycle_min",
                          "gps_share", "buses"]].to_csv(OUT / f"chosen_peak_{name}.csv", index=False)
    (OUT / "variants" / f"{name}.json").write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    return out


def p85_compare(ctx, net: dict, s: P.Strategy) -> dict:
    """選んだ路線の 18 時の 85% / 中央値: 日ごとに路線の時間を足してから 85% をとる（採用）と、
    辺ごとの 85% を足した場合（辺どうしが完全に連動すると仮定するのと同じ。過大）。"""
    from . import p4_route_speed as RS
    from . import p4_speed as V
    stations = P.candidate_stations(ctx, s).set_index("stop_name")
    slow, indep = [], []
    for p in net["plans"]:
        if not p["routes"]:
            continue
        st = stations.loc[p["station"]]
        v = V.local_speed(ctx.links, st.stop_lat, st.stop_lon, fallback=ctx.city)
        local = pd.Series(3.6 / v.reindex(range(24))).ffill().bfill().to_numpy()
        st_row = st.copy()
        st_row["stop_name"] = p["station"]
        lr = P._local_ratio(ctx, st_row)
        for r in p["routes"]:
            pairs, lengths = P._legs(P._graph(ctx, s), r["nodes"])
            rt = RS.route_time(P._speed_model(ctx), pairs, lengths, local, s.speed_direction, P._link_days(ctx), lr,
                               with_indep=True)
            slow.append(rt["slow"][P.PEAK_HOUR])
            indep.append(rt["indep"][P.PEAK_HOUR])
    a, b = pd.Series(slow), pd.Series(indep)
    return {"routes": int(len(a)), "ratio_daily_route_sum": _dist3(a), "ratio_sum_of_link_p85": _dist3(b)}


def _dist3(x: pd.Series) -> dict:
    q = x.quantile([0.1, 0.5, 0.9])
    return {"mean": round(float(x.mean()), 3), **{f"p{int(k * 100)}": round(float(v), 3) for k, v in q.items()}}


def candidate_change(a: str, b: str) -> dict:
    """候補の路線（同じ候補）の 18 時の 1 周の時間の、案 a → 案 b の変化。"""
    x = pd.read_csv(OUT / f"cand_peak_{a}.csv").set_index("route")
    y = pd.read_csv(OUT / f"cand_peak_{b}.csv").set_index("route")
    j = x.add_suffix("_a").join(y.add_suffix("_b"), how="inner")
    d = j.cycle_min_b / j.cycle_min_a - 1
    km = j.cycle_km_a
    return {"from": a, "to": b, "candidates": int(len(j)),
            "cycle_change_%": _dist(d * 100),
            "share_slower_than_5%": round(float((d > 0.05).mean()), 3),
            "share_faster_than_5%": round(float((d < -0.05).mean()), 3),
            "gps_share_by_km_to": round(float((j.gps_share_b * km).sum() / km.sum()), 3),
            "corr_cycle_a_b": round(float(np.corrcoef(j.cycle_min_a, j.cycle_min_b)[0, 1]), 3)}


def route_detail(ctx, name: str = "route_roads_dir_p85_buffer") -> dict:
    """本番（tsh.p4_plan.Strategy の既定。所要時間の求め方は案 name と同じ）で選んだ路線ごとに、18 時の 1 周の時間を
    各案の求め方で数え直す（同じ路線で比べる）。往復は行き（駅から離れる）・帰り（駅へ向かう）の走る時間を、
    向きを分ける・分けない で出す。"""
    from . import p4_route_speed as RS
    from . import p4_speed as V
    s0 = P.Strategy()
    net = P.build(ctx, s0)
    stations = P.candidate_stations(ctx, s0).set_index("stop_name")
    g = P._graph(ctx, s0)
    rows = []
    for p in net["plans"]:
        if not p["routes"]:
            continue
        st = stations.loc[p["station"]].copy()
        st["stop_name"] = p["station"]
        v = V.local_speed(ctx.links, st.stop_lat, st.stop_lon, fallback=ctx.city)
        local = pd.Series(3.6 / v.reindex(range(24))).ffill().bfill().to_numpy()
        for r in p["routes"]:
            row = {"route": r["name"], "station": p["station"], "kind": r["kind"],
                   "cycle_km": round(r["cycle_m"] / 1000, 2)}
            for vn, sv in VARIANTS.items():
                h = P.route_hours(ctx, r, v, sv, st).set_index("hour")
                row[f"cycle_{vn}"] = round(float(h.cycle_min[P.PEAK_HOUR]), 1)
                if vn == name:
                    row["gps_share"] = round(float(h.gps_share[P.PEAK_HOUR]), 3)
            if r["kind"] != "loop":
                pairs, lengths = P._legs(g, r["nodes"])
                k = int(np.searchsorted(np.cumsum(lengths), r["out_m"] - 1e-6)) + 1   # 行きの辺の数
                row["out_km"], row["back_km"] = round(r["out_m"] / 1000, 2), round(r["back_m"] / 1000, 2)
                for d in (True, False):
                    tag = "dir" if d else "pooled"
                    out_t = RS.route_time(P._speed_model(ctx), pairs[:k], lengths[:k], local, d)["run_min"]
                    back_t = RS.route_time(P._speed_model(ctx), pairs[k:], lengths[k:], local, d)["run_min"]
                    row[f"out_min_{tag}"] = round(float(out_t[P.PEAK_HOUR]), 1)
                    row[f"back_min_{tag}"] = round(float(back_t[P.PEAK_HOUR]), 1)
            rows.append(row)
    df = pd.DataFrame(rows)
    df.to_csv(OUT / "chosen_routes_by_method.csv", index=False)
    ob = df.dropna(subset=["out_min_dir"])
    # 行き・帰りの平均の速さ（km/h）の差（帰りは別の道を通ることがあるので、時間でなく速さで比べる）
    def _speed_gap(t: str) -> pd.Series:
        vo = ob.out_km / ob[f"out_min_{t}"] * 60
        vb = ob.back_km / ob[f"back_min_{t}"] * 60
        return (vb / vo - 1).abs() * 100
    asym = {t: _dist(_speed_gap(t)) for t in ("dir", "pooled")}
    out = {"variant": name, "routes": int(len(df)),
           "cycle_change_vs_station_avg_%": _dist((df[f"cycle_{name}"] / df["cycle_station_avg"] - 1) * 100),
           "out_vs_back_speed_abs_diff_%_18h": asym}
    (OUT / "chosen_routes_by_method.json").write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    return out


def summary() -> dict:
    vs = {p.stem: json.loads(p.read_text(encoding="utf-8")) for p in sorted((OUT / "variants").glob("*.json"))}
    have = set(vs)
    pairs = [("station_avg", "route_roads"), ("route_roads", "route_roads_dir"),
             ("route_roads", "route_roads_p85_run"), ("route_roads_dir", "route_roads_dir_p85_buffer")]
    extra = {}
    det = OUT / "chosen_routes_by_method.json"
    if det.exists():
        extra["chosen_routes_by_method"] = json.loads(det.read_text(encoding="utf-8"))
    cur = P.RESULTS / "feeder_summary.json"
    if cur.exists():   # このブランチの本番（既定 = route_roads_dir_p85_buffer）
        fs = json.loads(cur.read_text(encoding="utf-8"))
        extra["production_this_branch"] = {k: fs.get(k) for k in list(PRODUCTION) + ["assumptions"]}
    out = {"production_main_fa1a34d": PRODUCTION, "variants": vs,
           "candidate_cycle_changes": [candidate_change(a, b) for a, b in pairs if {a, b} <= have], **extra}
    (OUT / "summary.json").write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    return out


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    args = sys.argv[1:]
    if args == ["summary"]:
        print(json.dumps(summary()["candidate_cycle_changes"], ensure_ascii=False, indent=1))
        return
    ctx = P.load_context()
    if args == ["routes"]:
        print(json.dumps(route_detail(ctx), ensure_ascii=False, indent=1))
        return
    for name in args or list(VARIANTS):
        out = evaluate(ctx, name, VARIANTS[name])
        print(json.dumps({k: out[k] for k in KEYS if k in out} | {"variant": name}, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
