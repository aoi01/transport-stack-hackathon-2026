"""問題4 の実験: 一方通行の道は片方向だけなので車道 6 m あれば使ってよいとしたら（docs/p4_oneway_experiment.md）。

本番の判定（tsh.p4_roads.classify）は両方向の道を前提に「片側 6 m」= 車道約 12 m を求めている。
一方通行（OSM の oneway=True）の道だけ、車線・ROW の根拠の閾値を片方向分にした classify(oneway_half=True) で
道を判定し直し、増える道を測り、本番と同じ設定で計画を作り直す。本番のファイルは上書きしない:

  python -m tsh.p4_oneway roads   → data/processed_v2/p4_oneway/roads.parquet、results/p4_oneway/roads_summary.json
  python -m tsh.p4_oneway plan    → results/p4_oneway/（要項の成果物一式と summary.json）

出力先は --data-out / --results-out で変えられる。本番の data/processed_v2/p4/roads.parquet は読むだけ。
"""
from __future__ import annotations

import argparse
import json
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

import numpy as np
import pandas as pd

from . import common as C
from . import p4_roads as RD

BASE_ROADS = C.PROCESSED / "p4" / "roads.parquet"
BASE_SUMMARY = C.RESULTS / "p4" / "feeder_summary.json"
BASE_ROUTES = C.RESULTS / "p4" / "feeder_routes.geojson"
DATA_OUT = C.PROCESSED / "p4_oneway"
RESULTS_OUT = C.RESULTS / "p4_oneway"
NEAR_STATION_M = 3500
PAIR_M = 40.0          # 逆向きの一方通行が並ぶとみなす距離（道の中点から相手の線まで）
PAIR_MIN_ANGLE = 150   # 向きの差（度）。180 に近いほど逆向き


# ---------- 道 ----------

def oneway_flags(path: Path = RD.OSM_GRAPH) -> pd.DataFrame:
    """OSM の drive の graphml から、道（u, v, key）ごとの oneway を読む（形は読まないので軽い）。"""
    key_id = None
    rows = []
    for _, el in ET.iterparse(path, events=("end",)):
        tag = el.tag.rsplit("}", 1)[-1]
        if tag == "key" and el.get("attr.name") == "oneway" and el.get("for") == "edge":
            key_id = el.get("id")
        elif tag == "edge":
            ow = next((d.text for d in el if d.get("key") == key_id), None)
            rows.append((int(el.get("source")), int(el.get("target")), int(el.get("id") or 0), ow))
            el.clear()
        elif tag == "node":
            el.clear()
    df = pd.DataFrame(rows, columns=["u", "v", "key", "oneway_raw"])
    return df.assign(oneway=df.oneway_raw.map(RD._is_true)).drop(columns="oneway_raw")


def reclassify(e: pd.DataFrame) -> pd.DataFrame:
    """本番の判定（eligible_base / reason_base）と、一方通行を片方向分にした判定（eligible / reason）。
    本番の判定が roads.parquet の eligible とそろうことを確かめる。"""
    base = RD.classify(e)
    if not (base.eligible.to_numpy() == e.eligible.to_numpy()).all():
        raise RuntimeError("本番の判定を再現できない（roads.parquet と classify がずれている）")
    half = RD.classify(e, oneway_half=True)
    return e.assign(eligible_base=base.eligible.to_numpy(), reason_base=base.reason.to_numpy(),
                    eligible=half.eligible.to_numpy(), reason=half.reason.to_numpy())


def _angle(geoms) -> np.ndarray:
    import shapely
    a = shapely.line_interpolate_point(geoms, 0.4, normalized=True)
    b = shapely.line_interpolate_point(geoms, 0.6, normalized=True)
    return np.degrees(np.arctan2(shapely.get_y(b) - shapely.get_y(a), shapely.get_x(b) - shapely.get_x(a)))


def opposite_partner(e, idx: np.ndarray, pool: np.ndarray, max_m: float = PAIR_M,
                     min_angle: float = PAIR_MIN_ANGLE) -> np.ndarray:
    """e の idx の道ごとに、pool の道のうち、中点から max_m 以内で逆向き（向きの差 min_angle 度以上）の道があるか。
    一方通行の対（片方向ずつの 2 本の道、または中央分離帯のある道の上下線）を見つける。"""
    import shapely
    out = np.zeros(len(idx), bool)
    if len(idx) == 0 or len(pool) == 0:
        return out
    g = e.geometry.to_numpy()
    mid = shapely.line_interpolate_point(g[idx], 0.5, normalized=True)
    ei, pi = shapely.STRtree(g[pool]).query(mid, predicate="dwithin", distance=max_m)
    ai, ap = _angle(g[idx]), _angle(g[pool])
    diff = np.abs((ai[ei] - ap[pi] + 180) % 360 - 180)
    out[np.unique(ei[diff >= min_angle])] = True     # 自分自身は向きの差 0 なので入らない
    return out


def _km(e: pd.DataFrame, mask=None) -> float:
    x = e if mask is None else e[np.asarray(mask, bool)]
    return round(float(x.length.sum() / 1000), 1)


def _km_by(e: pd.DataFrame, mask, col: str) -> dict:
    x = e[np.asarray(mask, bool)]
    s = (x.groupby(x[col].astype(str)).length.sum() / 1000).sort_values(ascending=False)
    return {k: round(float(v), 1) for k, v in s.items()}


def station_xy() -> np.ndarray:
    """計画の候補の駅（デリー市内・需要 2 万以上。tsh.p4_plan.load_context と同じ）の UTM 座標。"""
    from . import p4_data as DATA
    from . import p4_stations as ST
    t = pd.read_parquet(ST.OUT / "station_table.parquet")
    t = t[t.in_delhi & (t.demand >= ST.MIN_DEMAND)]
    return DATA.to_utm(t.stop_lon.to_numpy(), t.stop_lat.to_numpy())


def road_stats(e, sxy: np.ndarray) -> dict:
    """増える道の集計。e は reclassify のあと（UTM の GeoDataFrame）。"""
    import shapely
    from scipy.spatial import cKDTree
    ow = e.oneway.to_numpy(bool)
    new = e.eligible.to_numpy() & ~e.eligible_base.to_numpy()
    mid = shapely.line_interpolate_point(e.geometry.to_numpy(), 0.5, normalized=True)
    d, _ = cKDTree(sxy).query(np.c_[shapely.get_x(mid), shapely.get_y(mid)], k=1)
    near = d <= NEAR_STATION_M
    idx = np.flatnonzero(new)
    pool = np.flatnonzero(ow & e.eligible.to_numpy())
    paired = np.zeros(len(e), bool)
    paired[idx] = opposite_partner(e, idx, pool)
    pwd_new = new & (e.reason.to_numpy() == "pwd")
    return {
        "km_total": _km(e), "km_eligible_base": _km(e, e.eligible_base), "km_eligible_oneway_half": _km(e, e.eligible),
        "oneway_km": _km(e, ow), "oneway_edges": int(ow.sum()),
        "oneway_km_eligible_base": _km(e, ow & e.eligible_base.to_numpy()),
        "oneway_km_by_highway": _km_by(e, ow, "highway"),
        "new_km": _km(e, new), "new_edges": int(new.sum()),
        "new_km_by_highway": _km_by(e, new, "highway"), "new_km_by_reason": _km_by(e, new, "reason"),
        "new_km_by_base_reason": _km_by(e, new, "reason_base"),
        "new_km_within_3500m_of_candidate_station": _km(e, new & near),
        "new_km_within_3500m_by_highway": _km_by(e, new & near, "highway"),
        "oneway_km_within_3500m": _km(e, ow & near),
        "new_km_with_opposite_oneway_within_40m": _km(e, paired),
        "new_km_without_opposite_oneway": _km(e, new & ~paired),
        "new_km_pwd_with_opposite_oneway": _km(e, pwd_new & paired),
        "pair_rule": f"midpoint within {PAIR_M:.0f} m of an eligible oneway edge with direction difference "
                     f">= {PAIR_MIN_ANGLE} deg",
        "candidate_stations": int(len(sxy)),
    }


def build_roads(data_out: Path, results_out: Path) -> dict:
    import geopandas as gpd
    if data_out.resolve() == BASE_ROADS.parent.resolve():
        raise RuntimeError("本番の data/processed_v2/p4 には書かない")
    e = gpd.read_parquet(BASE_ROADS)
    flags = oneway_flags()
    e = e.merge(flags, on=["u", "v", "key"], how="left", validate="one_to_one")
    if e.oneway.isna().any():
        raise RuntimeError(f"graphml に無い道が {int(e.oneway.isna().sum())} 本ある")
    e = reclassify(e.assign(oneway=e.oneway.astype(bool)))
    stats = road_stats(e, station_xy())
    data_out.mkdir(parents=True, exist_ok=True)
    results_out.mkdir(parents=True, exist_ok=True)
    e.to_parquet(data_out / "roads.parquet", index=False)
    (results_out / "roads_summary.json").write_text(json.dumps(stats, ensure_ascii=False, indent=1), encoding="utf-8")
    return stats


# ---------- 計画 ----------

def new_pairs(roads_new: pd.DataFrame) -> set:
    """一方通行の実験で、向きを持つ網に新しく入る道（u, v）。本番の網に同じ (u, v) があるものは除く。"""
    from . import p4_data as DATA
    base = DATA.directed_edges(roads_new.assign(eligible=roads_new.eligible_base))
    new = DATA.directed_edges(roads_new)
    return set(zip(new.u, new.v, strict=True)) - set(zip(base.u, base.v, strict=True))


def route_rows(net: dict, g, added: set) -> pd.DataFrame:
    """路線ごとの、新しい道の km・行きと帰りが別の道か・帰りが行きより何 % 長いか。"""
    rows = []
    for p in net["plans"]:
        for r in p["routes"]:
            full = list(r["nodes"])
            pairs = list(zip(full[:-1], full[1:], strict=True))
            new_m = sum(g[a][b]["length"] for a, b in pairs if (a, b) in added)
            split = r["kind"] != "loop" and full != full[::-1]
            rows.append({"route": r["name"], "station": p["station"], "kind": r["kind"],
                         "length_km": round(r["length_m"] / 1000, 2), "cycle_km": round(r["cycle_m"] / 1000, 2),
                         "new_oneway_km": round(new_m / 1000, 3), "uses_new_oneway": new_m > 0,
                         "out_km": None if r["out_m"] is None else round(r["out_m"] / 1000, 2),
                         "back_km": None if r["back_m"] is None else round(r["back_m"] / 1000, 2),
                         "back_differs_from_out": bool(split),
                         "back_longer_%": round((r["back_m"] / r["out_m"] - 1) * 100, 1)
                         if r["kind"] != "loop" and r["out_m"] else None,
                         "new_people": round(r["new_pop"]), "wrong_way_m": round(r["wrong_way_m"], 1)})
    return pd.DataFrame(rows)


KEYS = ["people_newly_served", "routes", "stations_with_routes", "loops", "mean_wait_min", "mean_wait_riders_min",
        "mean_wait_newly_served_min", "departures_per_weekday", "chargers_total", "chargers_max_per_station",
        "min_km_left_incl_depot", "route_km_driven_against_oneway_%", "all_constraints_met", "all_range_ok",
        "riders_daily_total_mid", "buses_peak", "route_km_median"]


def build_plan(data_out: Path, results_out: Path) -> dict:
    import geopandas as gpd

    from . import p4_data as DATA
    from . import p4_plan as P
    from . import p4_report as REP
    roads = data_out / "roads.parquet"
    if not roads.exists():
        raise FileNotFoundError(f"{roads} が無い。先に python -m tsh.p4_oneway roads")
    DATA.ROADS = roads                 # 実験の道を読む（本番のファイルは読まない・書かない）
    P.RESULTS = results_out            # 成果物を results/p4_oneway に
    ctx = P.load_context()
    net = P.build(ctx, P.Strategy())
    rep = REP.write(ctx, net)
    checks = pd.read_csv(results_out / "feeder_constraint_check.csv")
    rr = route_rows(net, ctx.g, new_pairs(gpd.read_parquet(roads)))
    rr.to_csv(results_out / "route_oneway_usage.csv", index=False)
    base = json.loads(BASE_SUMMARY.read_text(encoding="utf-8"))
    base_routes = json.loads(BASE_ROUTES.read_text(encoding="utf-8"))["features"]
    base_st = {f["properties"]["station"] for f in base_routes}
    new_st = set(rr.station)
    use = rr[rr.uses_new_oneway]
    ob = rr[rr.kind != "loop"]
    split = ob[ob.back_differs_from_out]
    use_split = use[use.back_differs_from_out & (use.kind != "loop")]
    out = {
        "experiment": "oneway_half: oneway roads need 6 m carriageway (OSM lanes>=2, PWD lanes>=2 / ROW>=12 m); "
                      "Papli threshold unchanged; no new evidence-less narrow roads",
        "strategy": "default Strategy() (copy rule merges up/down, fleet by estimated riders)",
        "production": {k: base.get(k) for k in KEYS},
        "oneway_half": {k: rep.get(k) for k in KEYS},
        "constraint_checks_all_true": {c: bool(checks[c].all()) for c in checks.columns if c != "route"},
        "routes_using_new_oneway_roads": int(len(use)),
        "routes_using_new_oneway_roads_back_differs": int(len(use_split)),
        "new_oneway_km_on_routes": round(float(use.new_oneway_km.sum()), 2),
        "out_and_back_routes": int(len(ob)), "out_and_back_routes_back_differs": int(len(split)),
        "back_longer_%_routes_using_new_oneway": {
            "mean": round(float(use_split["back_longer_%"].mean()), 1) if len(use_split) else None,
            "median": round(float(use_split["back_longer_%"].median()), 1) if len(use_split) else None,
            "max": round(float(use_split["back_longer_%"].max()), 1) if len(use_split) else None},
        "back_longer_%_all_split_routes": {
            "mean": round(float(split["back_longer_%"].mean()), 1) if len(split) else None,
            "median": round(float(split["back_longer_%"].median()), 1) if len(split) else None},
        "stations_added_vs_production": sorted(new_st - base_st),
        "stations_dropped_vs_production": sorted(base_st - new_st),
        "examples_using_new_oneway": use.sort_values("new_oneway_km", ascending=False).head(5).to_dict("records"),
    }
    out["delta"] = {k: round(out["oneway_half"][k] - out["production"][k], 2)
                    for k in KEYS if isinstance(out["production"].get(k), (int, float))
                    and not isinstance(out["production"].get(k), bool)
                    and isinstance(out["oneway_half"].get(k), (int, float))}
    rs = results_out / "roads_summary.json"
    if rs.exists():
        out["roads"] = json.loads(rs.read_text(encoding="utf-8"))
    (results_out / "summary.json").write_text(json.dumps(out, ensure_ascii=False, indent=1, default=str),
                                              encoding="utf-8")
    return out


def main(argv: list[str] | None = None) -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("step", choices=["roads", "plan"])
    ap.add_argument("--data-out", type=Path, default=DATA_OUT)
    ap.add_argument("--results-out", type=Path, default=RESULTS_OUT)
    a = ap.parse_args(argv)
    if a.results_out.resolve() == (C.RESULTS / "p4").resolve():
        raise SystemExit("本番の results/p4 には書かない")
    res = build_roads(a.data_out, a.results_out) if a.step == "roads" else build_plan(a.data_out, a.results_out)
    print(json.dumps({k: v for k, v in res.items() if k not in ("roads", "examples_using_new_oneway")},
                     ensure_ascii=False, indent=1, default=str))


if __name__ == "__main__":
    main()
