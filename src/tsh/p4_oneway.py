"""問題4: 一方通行の道は片方向だけなので車道 6 m あれば使ってよいとする（docs/p4_oneway_experiment.md）。

ブランチ feat/p4-final-oneway では、これが本番の道の判定（メンターが「一方通行は車道 6 m でよい」と確認した場合の版）。
今までの判定（tsh.p4_roads.classify）は両方向の道を前提に「片側 6 m」= 車道約 12 m を求めている。
一方通行（OSM の oneway=True）の道だけ、車線・ROW の根拠の閾値を片方向分にした classify(oneway_half=True) で
道を判定し直す。本番の計画（tsh.p4_plan、Strategy.oneway_6m=True）はこの表（tsh.p4_data.ROADS_ONEWAY）を読み、
今までの判定で作る版は比べる版 no_oneway_6m（tsh.p4_compare）:

  python -m tsh.p4_oneway roads   → data/processed_v2/p4_final_oneway/roads.parquet（= tsh.p4_data.ROADS_ONEWAY）、
                                    results/p4_oneway/roads_summary.json
  python -m tsh.p4_oneway plan    → 前の実験（本番がまだ今までの判定だったとき）の計画。results/p4_oneway/
                                    （今は本番そのものなので作り直していない。記録として残す）
  python -m tsh.p4_oneway plan --variant divided
                                  → 中央分離帯のある道の片側だけ OSM の車線 2 以上で可にする版（採らなかった）

出力先は --data-out / --results-out で変えられる。data/processed_v2/p4/roads.parquet は読むだけ。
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
DATA_OUT = C.PROCESSED / "p4_final_oneway"   # 前の実験の data/processed_v2/p4_oneway は上書きしない
RESULTS_OUT = C.RESULTS / "p4_oneway"
NEAR_STATION_M = 3500
PAIR_M = 40.0          # 逆向きの一方通行が並ぶとみなす距離（道の中点から相手の線まで）
PAIR_MIN_ANGLE = 150   # 向きの差（度）。180 に近いほど逆向き


# ---------- 道 ----------

ATTRS = ("oneway", "name", "junction")


def oneway_flags(path: Path = RD.OSM_GRAPH) -> pd.DataFrame:
    """OSM の drive の graphml から、道（u, v, key）ごとの oneway・name・junction を読む（形は読まないので軽い）。"""
    ids: dict[str, str] = {}
    rows = []
    for _, el in ET.iterparse(path, events=("end",)):
        tag = el.tag.rsplit("}", 1)[-1]
        if tag == "key" and el.get("attr.name") in ATTRS and el.get("for") == "edge":
            ids[el.get("id")] = el.get("attr.name")
        elif tag == "edge":
            vals = {ids[d.get("key")]: d.text for d in el if d.get("key") in ids}
            rows.append((int(el.get("source")), int(el.get("target")), int(el.get("id") or 0),
                         *(vals.get(a) for a in ATTRS)))
            el.clear()
        elif tag == "node":
            el.clear()
    df = pd.DataFrame(rows, columns=["u", "v", "key", "oneway_raw", "name", "junction"])
    return df.assign(oneway=df.oneway_raw.map(RD._is_true)).drop(columns="oneway_raw")


def reclassify(e: pd.DataFrame) -> pd.DataFrame:
    """本番の判定（eligible_base / reason_base）と、一方通行を片方向分にした判定（eligible / reason）。
    本番の判定が roads.parquet の eligible とそろうことを確かめる。"""
    base = RD.classify(e)
    if not (base.eligible.to_numpy() == e.eligible.to_numpy()).all():
        raise RuntimeError("本番の判定を再現できない（roads.parquet と classify がずれている）")
    half = RD.classify(e, oneway_half=True)
    out = e.assign(eligible_base=base.eligible.to_numpy(), reason_base=base.reason.to_numpy(),
                   eligible=half.eligible.to_numpy(), reason=half.reason.to_numpy())
    if "geometry" in e:                 # 中央分離帯のある道の片側だけ車線 2 以上にする版（判定の直し）
        out["divided_pair"] = RD.divided_pairs(e)
        div = RD.classify(out.drop(columns=["eligible", "reason"]), divided_pair_lanes=True)
        out["eligible_divided"] = div.eligible.to_numpy()
        out["reason_divided"] = div.reason.to_numpy()
    return out


def as_variant(e: pd.DataFrame, variant: str) -> pd.DataFrame:
    """eligible / reason を版の判定にした表（計画はこの eligible で道の網を作る）。"""
    if variant == "all":
        return e
    return e.assign(eligible_all=e.eligible, reason_all=e.reason,
                    eligible=e.eligible_divided, reason=e.reason_divided)


def pair_examples(e, n: int = 15) -> list[dict]:
    """判定の直しで新しく使えるようになる道の、名前ごとの km（例）。"""
    new = e.eligible.to_numpy() & ~e.eligible_base.to_numpy()
    x = e[new]
    nm = x["name"].fillna("(no name)").astype(str) if "name" in x else pd.Series("(no name)", index=x.index)
    g = x.groupby(nm).agg(km=("length", lambda v: v.sum() / 1000), highway=("highway", "first"),
                          lanes=("lanes", "first"), edges=("length", "size")).sort_values("km", ascending=False)
    return [{"name": k, "km": round(float(r.km), 2), "highway": r.highway, "lanes": r.lanes, "edges": int(r.edges)}
            for k, r in g.head(n).iterrows()]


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
    sxy = station_xy()
    stats = road_stats(e, sxy)
    d = as_variant(e, "divided")
    stats_div = road_stats(d, sxy) | {
        "divided_pair_oneway_km": _km(d, d.divided_pair), "divided_pair_oneway_edges": int(d.divided_pair.sum()),
        "oneway_km_not_divided_pair": _km(d, d.oneway & ~d.divided_pair),
        "new_km_vs_all_oneway_variant": _km(e, e.eligible & ~e.eligible_base),
        "pair_rule": f"oneway, not a roundabout, an opposite oneway (local direction >= {RD.DIVIDED_MIN_ANGLE} deg) "
                     f"within {RD.DIVIDED_MAX_M:.0f} m of the midpoint, nearest point not within "
                     f"{RD.DIVIDED_END_M:.0f} m of its ends, same name or both unnamed",
        "examples_by_name": pair_examples(d)}
    data_out.mkdir(parents=True, exist_ok=True)
    results_out.mkdir(parents=True, exist_ok=True)
    e.to_parquet(data_out / "roads.parquet", index=False)
    d.to_parquet(data_out / "roads_divided.parquet", index=False)
    (results_out / "roads_summary.json").write_text(json.dumps(stats, ensure_ascii=False, indent=1), encoding="utf-8")
    (results_out / "roads_summary_divided.json").write_text(json.dumps(stats_div, ensure_ascii=False, indent=1),
                                                            encoding="utf-8")
    return {"all": stats, "divided": stats_div}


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


def _route_stats(rr: pd.DataFrame) -> dict:
    use = rr[rr.uses_new_oneway]
    ob = rr[rr.kind != "loop"]
    split = ob[ob.back_differs_from_out]
    use_split = use[use.back_differs_from_out & (use.kind != "loop")]

    def agg(x: pd.DataFrame, keys=("mean", "median", "max")) -> dict:
        v = x["back_longer_%"]
        return {k: (round(float(getattr(v, k)()), 1) if len(x) else None) for k in keys}
    return {
        "routes_using_new_oneway_roads": int(len(use)),
        "routes_using_new_oneway_roads_back_differs": int(len(use_split)),
        "new_oneway_km_on_routes": round(float(use.new_oneway_km.sum()), 2),
        "out_and_back_routes": int(len(ob)), "out_and_back_routes_back_differs": int(len(split)),
        "back_longer_%_routes_using_new_oneway": agg(use_split),
        "back_longer_%_all_split_routes": agg(split, ("mean", "median")),
        "examples_using_new_oneway": use.sort_values("new_oneway_km", ascending=False).head(5).to_dict("records"),
    }


def _delta(a: dict, b: dict) -> dict:
    return {k: round(b[k] - a[k], 2) for k in KEYS
            if isinstance(a.get(k), (int, float)) and not isinstance(a.get(k), bool)
            and isinstance(b.get(k), (int, float))}


def run_variant(roads: Path, out_dir: Path) -> tuple[dict, pd.DataFrame, dict]:
    """道の表 roads で本番と同じ設定の計画を作り、out_dir に成果物を書く。返り値: 全体の集計、路線ごと、制約の確認。"""
    import geopandas as gpd

    from . import p4_data as DATA
    from . import p4_plan as P
    from . import p4_report as REP
    if not roads.exists():
        raise FileNotFoundError(f"{roads} が無い。先に python -m tsh.p4_oneway roads")
    DATA.ROADS_ONEWAY = roads          # 版の道を読む（eligible 列で網を作る）
    P.RESULTS = out_dir                # 成果物を実験の場所に
    ctx = P.load_context()
    net = P.build(ctx, P.Strategy())
    rep = REP.write(ctx, net)
    checks = pd.read_csv(out_dir / "feeder_constraint_check.csv")
    rr = route_rows(net, ctx.g, new_pairs(gpd.read_parquet(roads)))
    rr.to_csv(out_dir / "route_oneway_usage.csv", index=False)
    return rep, rr, {c: bool(checks[c].all()) for c in checks.columns if c != "route"}


def _base() -> tuple[dict, set]:
    base = json.loads(BASE_SUMMARY.read_text(encoding="utf-8"))
    st = {f["properties"]["station"] for f in json.loads(BASE_ROUTES.read_text(encoding="utf-8"))["features"]}
    return base, st


def build_plan(data_out: Path, results_out: Path) -> dict:
    """一方通行すべてを片方向分にした版（前回の実験）。results_out/summary.json。"""
    rep, rr, checks = run_variant(data_out / "roads.parquet", results_out)
    base, base_st = _base()
    new_st = set(rr.station)
    out = {
        "experiment": "oneway_half: oneway roads need 6 m carriageway (OSM lanes>=2, PWD lanes>=2 / ROW>=12 m); "
                      "Papli threshold unchanged; no new evidence-less narrow roads",
        "strategy": "default Strategy() (copy rule merges up/down, fleet by estimated riders)",
        "production": {k: base.get(k) for k in KEYS},
        "oneway_half": {k: rep.get(k) for k in KEYS},
        "constraint_checks_all_true": checks,
        **_route_stats(rr),
        "stations_added_vs_production": sorted(new_st - base_st),
        "stations_dropped_vs_production": sorted(base_st - new_st),
    }
    out["delta"] = _delta(out["production"], out["oneway_half"])
    rs = results_out / "roads_summary.json"
    if rs.exists():
        out["roads"] = json.loads(rs.read_text(encoding="utf-8"))
    (results_out / "summary.json").write_text(json.dumps(out, ensure_ascii=False, indent=1, default=str),
                                              encoding="utf-8")
    return out


def build_plan_divided(data_out: Path, results_out: Path) -> dict:
    """中央分離帯のある道の片側だけ OSM の車線 2 以上で可にする版（判定の直し）。成果物は results_out/divided/、
    本番・一方通行すべての版（results_out/summary.json）と並べて results_out/summary_divided.json。"""
    prev_path = results_out / "summary.json"
    if not prev_path.exists():
        raise FileNotFoundError(f"{prev_path} が無い。先に python -m tsh.p4_oneway plan")
    prev = json.loads(prev_path.read_text(encoding="utf-8"))
    rep, rr, checks = run_variant(data_out / "roads_divided.parquet", results_out / "divided")
    base, base_st = _base()
    prev_st = set(pd.read_csv(results_out / "route_oneway_usage.csv").station)
    new_st = set(rr.station)
    cols = {"production": {k: base.get(k) for k in KEYS}, "oneway_all": prev["oneway_half"],
            "divided_pair": {k: rep.get(k) for k in KEYS}}
    out = {
        "experiment": "divided_pair_lanes: only oneway carriageways of divided roads (opposite oneway within "
                      f"{RD.DIVIDED_MAX_M:.0f} m, same name or both unnamed, not roundabouts) use OSM lanes>=2; "
                      "PWD and Papli unchanged; other oneway roads unchanged",
        "strategy": "default Strategy() (copy rule merges up/down, fleet by estimated riders)",
        "columns": cols,
        "delta_vs_production": {"oneway_all": _delta(cols["production"], cols["oneway_all"]),
                                "divided_pair": _delta(cols["production"], cols["divided_pair"])},
        "constraint_checks_all_true": {"oneway_all": prev.get("constraint_checks_all_true"), "divided_pair": checks},
        "stations_vs_production": {
            "oneway_all": {"added": prev.get("stations_added_vs_production"),
                           "dropped": prev.get("stations_dropped_vs_production")},
            "divided_pair": {"added": sorted(new_st - base_st), "dropped": sorted(base_st - new_st)}},
        "stations_divided_vs_oneway_all": {"added": sorted(new_st - prev_st), "dropped": sorted(prev_st - new_st)},
        "routes_divided": _route_stats(rr),
    }
    rs = results_out / "roads_summary_divided.json"
    if rs.exists():
        out["roads"] = json.loads(rs.read_text(encoding="utf-8"))
    (results_out / "summary_divided.json").write_text(json.dumps(out, ensure_ascii=False, indent=1, default=str),
                                                      encoding="utf-8")
    return out


def main(argv: list[str] | None = None) -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("step", choices=["roads", "plan"])
    ap.add_argument("--variant", choices=["all", "divided"], default="all")
    ap.add_argument("--data-out", type=Path, default=DATA_OUT)
    ap.add_argument("--results-out", type=Path, default=RESULTS_OUT)
    a = ap.parse_args(argv)
    if a.results_out.resolve() == (C.RESULTS / "p4").resolve():
        raise SystemExit("本番の results/p4 には書かない")
    if a.step == "roads":
        res = build_roads(a.data_out, a.results_out)
    elif a.variant == "all":
        res = build_plan(a.data_out, a.results_out)
    else:
        res = build_plan_divided(a.data_out, a.results_out)
    print(json.dumps({k: v for k, v in res.items() if k not in ("roads", "examples_using_new_oneway")},
                     ensure_ascii=False, indent=1, default=str))


if __name__ == "__main__":
    main()
