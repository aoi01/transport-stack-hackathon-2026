"""問題4: できあがった路線（results/p4/feeder_routes.geojson）が、今のバス路線とどれだけ重なるかを測る
（python -m tsh.p4_overlap → results/p4/overlap/overlap_summary.json, route_overlap.csv）。

要項「今の路線をなぞるだけの路線は避ける」を、主張ではなく数で示すため。路線ごとに:
  overlap_any_bus      1 周の道のりのうち、既存のバス（GTFS の shapes）が走る道の割合（計画と同じ道の網の bus）
  copy_route_id        1 周の道のりのうち、同じ道を通る割合が最も大きい既存の 1 路線（GTFS の route_id。上り・下りは別）
  copy_of_one_route    その割合（前のルール。本番の制約は下の copy_line で 70% 以下）
  copy_line            上り・下りを 1 本にまとめた（route_short_name の末尾の UP / DOWN を外した）系統で数えた場合
                       （本番の計画の制約。tsh.p4_plan.Strategy.copy_merge_directions = True）
  far_stop_share       フィーダーのバス停のうち、既存のバス停から 400 m より遠いもの（= 今バスの無いところ）の割合
  new_people           路線網全体で、この路線で新しくバスが使えるようになる人（計画の値）
全体: 割合の分布、既存のバスの走らない道の km の割合、上限を下げたら失う人（路線を除くだけ。計画は作り直さない）。
python -m tsh.p4_overlap variant 0.5 0.3 は、「どれかの既存バスが走る道」の割合に上限をかけて計画を作り直す
（tsh.p4_plan.Strategy.max_any_bus。重い）→ results/p4/overlap/variant_any_bus.json
python -m tsh.p4_overlap copy_merged は、70% のコピーの判定を上り・下りを別に数える前のルールで作り直し、本番
（まとめて数える。tsh.p4_plan.Strategy.copy_merge_directions）と並べる（重い）
→ results/p4/overlap/variant_copy_merged.json

座標は UTM 43N（メートル）。データを読まない関数（下の「純粋な関数」）は tests/test_p4_overlap.py で確かめる。
"""
from __future__ import annotations

import json

import numpy as np
import pandas as pd
from scipy.spatial import cKDTree

from . import common as C
from . import p4_data as DATA
from . import p4_routes as R

OUT = C.RESULTS / "p4" / "overlap"
ROUTES_GEOJSON = C.RESULTS / "p4" / "feeder_routes.geojson"
THRESHOLDS = (0.7, 0.5, 0.3, 0.2)
HIST_BINS = tuple(np.round(np.arange(0.0, 1.0001, 0.1), 1))
NODE_TOL_M = 2.0     # geojson の座標（小数 6 桁 ≈ 0.1 m）を道の網の交差点に戻すときの許容


# ---------------- 純粋な関数 ----------------

def best_share(lengths: np.ndarray, keys_on_edge: list[set]) -> tuple[str | None, float]:
    """道のりのうち、同じ鍵（既存の路線）の道を通る割合が最も大きい鍵と、その割合。R.copy_share の鍵つき版。"""
    total = float(np.sum(lengths))
    shared: dict = {}
    for length, ks in zip(lengths, keys_on_edge, strict=True):
        for k in ks:
            shared[k] = shared.get(k, 0.0) + float(length)
    if total <= 0 or not shared:
        return None, 0.0
    k = max(shared, key=lambda q: (shared[q], str(q)))
    return k, shared[k] / total


line_name = R.line_name     # 上り・下りをまとめた系統の名前（tsh.p4_routes に置く。計画の変種でも使う）
to_lines = R.to_lines


def far_share(stops: np.ndarray, existing: np.ndarray, radius_m: float = R.WALK_M) -> float:
    """バス停 stops のうち、既存のバス停 existing のどれからも radius_m より遠いものの割合。"""
    if len(stops) == 0:
        return 0.0
    if len(existing) == 0:
        return 1.0
    d, _ = cKDTree(existing).query(stops, k=1)
    return float(np.mean(d > radius_m))


def describe(values, bins=HIST_BINS) -> dict:
    """割合の分布（平均・中央値・四分位・最小・最大）と、ヒストグラムの区切りと数。"""
    v = np.asarray(values, float)
    counts, edges = np.histogram(v, bins=np.asarray(bins, float))
    return {"n": int(len(v)), "mean": round(float(v.mean()), 4), "median": round(float(np.median(v)), 4),
            "q1": round(float(np.quantile(v, 0.25)), 4), "q3": round(float(np.quantile(v, 0.75)), 4),
            "min": round(float(v.min()), 4), "max": round(float(v.max()), 4),
            "hist_edges": [round(float(e), 2) for e in edges], "hist_counts": [int(c) for c in counts]}


def union_people(weights: np.ndarray, covers: list[np.ndarray]) -> float:
    """路線ごとにカバーする人口のマスの番号 covers を重ねて（同じ人は 1 回だけ）数えた人。weights は数える人
    （今バスの使える人は 0 にしておく）。"""
    if not covers:
        return 0.0
    idx = np.unique(np.concatenate([np.asarray(c, np.int64) for c in covers]))
    return float(weights[idx].sum())


def cap_loss(shares: np.ndarray, weights: np.ndarray, covers: list[np.ndarray],
             thresholds=THRESHOLDS) -> list[dict]:
    """重なりの上限を thresholds に下げ、超える路線を除いたら（計画は作り直さない）、新しくバスが使えるように
    なる人がどれだけ減るか。"""
    shares = np.asarray(shares, float)
    base = union_people(weights, covers)
    out = []
    for t in thresholds:
        keep = shares <= t + 1e-9
        kept = union_people(weights, [c for c, k in zip(covers, keep, strict=True) if k])
        out.append({"max_share": t, "routes_removed": int((~keep).sum()), "routes_kept": int(keep.sum()),
                    "newly_served_kept": round(kept), "newly_served_lost": round(base - kept),
                    "lost_%": round((base - kept) / base * 100, 1) if base > 0 else 0.0})
    return out


def nodes_from_coords(xy: np.ndarray, tree: cKDTree, node_ids: np.ndarray, tol_m: float = NODE_TOL_M) -> list:
    """折れ線の頂点（UTM）を道の網の交差点に戻す。tol_m より遠い頂点があれば ValueError。"""
    d, i = tree.query(xy, k=1)
    if np.any(d > tol_m):
        raise ValueError(f"交差点に戻せない頂点がある（最大 {float(np.max(d)):.1f} m）")
    return [node_ids[k] for k in i]


# ---------------- データを読む部分 ----------------

def _edges(g, nodes: list) -> tuple[np.ndarray, np.ndarray, list[set]]:
    pairs = list(zip(nodes[:-1], nodes[1:], strict=True))
    lengths = np.array([g[a][b]["length"] for a, b in pairs], float)
    bus = np.array([g[a][b]["bus"] for a, b in pairs], bool)
    return lengths, bus, [g[a][b]["routes"] for a, b in pairs]


def _route_rows(feats, g, tree, node_ids, existing, line_of, short_of, pop, weights):
    rows, covers, used = [], [], {}
    for f in feats:
        p = f["properties"]
        line = np.asarray(f["geometry"]["coordinates"], float)
        nodes = nodes_from_coords(DATA.to_utm(line[:, 0], line[:, 1]), tree, node_ids)
        lengths, bus, rs = _edges(g, nodes)
        for (a, b), ln, on in zip(zip(nodes[:-1], nodes[1:], strict=True), lengths, bus, strict=True):
            used[frozenset((a, b))] = (ln, on)      # 道の向かい側・往復で同じ道は 1 回だけ（道の km 用）
        rid, cp = best_share(lengths, rs)
        lname, cpl = best_share(lengths, to_lines(rs, line_of))
        st = np.asarray(p["stops"], float)
        sxy = DATA.to_utm(st[:, 0], st[:, 1])
        cov = np.flatnonzero(R.covered(pop, sxy))
        covers.append(cov)
        rows.append({"route": p["route"], "station": p["station"], "kind": p["kind"],
                     "cycle_km": round(float(lengths.sum()) / 1000, 3),
                     "km_on_existing_bus_roads": round(float(lengths[bus].sum()) / 1000, 3),
                     "overlap_any_bus": round(R.overlap_share(lengths, bus), 4),
                     "copy_route_id": rid, "copy_route_name": short_of.get(rid), "copy_of_one_route": round(cp, 4),
                     "copy_line": lname, "copy_of_one_line_both_directions": round(cpl, 4),
                     "stops": int(len(sxy)), "far_stop_share": round(far_share(sxy, existing), 4),
                     "new_people": int(p["new_people"]), "people_newly_served_alone": round(weights[cov].sum()),
                     "plan_overlap_any_bus": p["overlap_any_bus"], "plan_copy_of_one_route": p["copy_of_one_route"],
                     "plan_copy_of_one_line": p.get("copy_of_one_line")})
    return pd.DataFrame(rows), covers, used


def _summary(df: pd.DataFrame, covers, used, weights) -> dict:
    km = df.cycle_km.sum()
    road_km = sum(ln for ln, _ in used.values()) / 1000
    road_bus_km = sum(ln for ln, on in used.values() if on) / 1000
    stops_far = float((df.far_stop_share * df.stops).sum() / df.stops.sum())
    return {
        "routes": int(len(df)),
        "overlap_any_bus": describe(df.overlap_any_bus),
        "copy_of_one_route": describe(df.copy_of_one_route),
        "copy_of_one_line_both_directions": describe(df.copy_of_one_line_both_directions),
        "far_stop_share": describe(df.far_stop_share),
        "route_km_total": round(float(km), 1),
        "route_km_on_roads_without_existing_bus_%":
            round(float((km - df.km_on_existing_bus_roads.sum()) / km * 100), 1),
        "road_km_distinct": round(road_km, 1),
        "road_km_distinct_without_existing_bus_%": round((road_km - road_bus_km) / road_km * 100, 1),
        "feeder_stops_total": int(df.stops.sum()),
        "feeder_stops_farther_than_400m_from_existing_stop_%": round(stops_far * 100, 1),
        "routes_with_any_bus_overlap_gt_0.5": int((df.overlap_any_bus > 0.5).sum()),
        "routes_with_copy_of_one_route_gt_0.5": int((df.copy_of_one_route > 0.5).sum()),
        "people_newly_served_all_routes": round(union_people(weights, covers)),
        "cap_any_bus_overlap": cap_loss(df.overlap_any_bus.to_numpy(), weights, covers),
        "cap_copy_of_one_route": cap_loss(df.copy_of_one_route.to_numpy(), weights, covers),
        "cap_copy_of_one_line_both_directions": cap_loss(df.copy_of_one_line_both_directions.to_numpy(),
                                                         weights, covers),
        "plan_values_match_%": round(float(np.mean(
            (np.abs(df.overlap_any_bus - df.plan_overlap_any_bus) <= 0.006)
            & (np.abs(df.copy_of_one_route - df.plan_copy_of_one_route) <= 0.006)
            & (np.abs(df.copy_of_one_line_both_directions - df.plan_copy_of_one_line.fillna(-9)) <= 0.006))) * 100, 1),
        "notes": {
            "existing_bus_roads": "road edges matched to GTFS shapes within 20 m (same road network as the plan)",
            "copy_of_one_route": "GTFS route_id; up and down directions are separate route_ids (the previous rule)",
            "copy_of_one_line_both_directions": "route_short_name without trailing UP/DOWN (the plan's rule, <= 70%)",
            "far_stop": f"feeder stop farther than {R.WALK_M} m from every GTFS stop",
            "cap_*": "routes over the cap are removed; the plan is not rebuilt (an upper bound on the loss "
                     "for removal only; a rebuild could replace some routes)",
        },
    }


def variant(caps: list[float]) -> list[dict]:
    """既存のバスが走る道の割合に上限 caps をかけて、計画を作り直したときの指標（tsh.p4_plan.metrics）。"""
    from . import p4_plan as P
    ctx = P.load_context()
    rows = []
    for cap in caps:
        net = P.build(ctx, P.Strategy(name=f"any_bus_le_{cap}", max_any_bus=cap))
        m = P.metrics(ctx, net)
        ov = [r["overlap"] for p in net["plans"] for r in p["routes"]]
        m["overlap_any_bus"] = describe(ov) if ov else None
        rows.append(m)
        print(json.dumps(m, ensure_ascii=False), flush=True)
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "variant_any_bus.json").write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
    return rows


def net_overlap(routes: list[dict]) -> dict:
    """計画の路線（tsh.p4_plan の route info: cycle_m, overlap, copy, copy_line）の重なりの集計。"""
    km = np.array([r["cycle_m"] for r in routes], float) / 1000
    ov = np.array([r["overlap"] for r in routes], float)
    return {"overlap_any_bus_mean": round(float(ov.mean()), 4),
            "route_km_on_roads_without_existing_bus_%": round(float((km * (1 - ov)).sum() / km.sum() * 100), 1),
            "copy_of_one_route_max": round(max(r["copy"] for r in routes), 4),
            "copy_of_one_line_both_directions_mean": round(float(np.mean([r["copy_line"] for r in routes])), 4),
            "copy_of_one_line_both_directions_max": round(max(r["copy_line"] for r in routes), 4),
            "routes_over_max_copy_both_directions": int(sum(r["copy_line"] > 0.7 + 1e-9 for r in routes))}


COMPARE_KEYS = ("people_newly_served", "routes", "stations_with_routes", "buses_peak", "mean_wait_min",
                "all_range_ok", "routes_respecting_oneway", "min_km_left_incl_depot")


def variant_copy_merged() -> dict:
    """「1 本の既存路線のコピー」（70%）を上り・下りを別に数える前のルールの変種と、本番（まとめて数える）を並べる
    （tsh.p4_compare の VARIANTS と同じやり方）→ results/p4/overlap/variant_copy_merged.json。"""
    from . import p4_plan as P
    variants = [P.Strategy(name="copy_per_direction", copy_merge_directions=False), P.Strategy(name="ours")]
    ctx = P.load_context()
    rows = []
    for s in variants:
        net = P.build(ctx, s)
        m = P.metrics(ctx, net)
        row = {k: m[k] for k in COMPARE_KEYS} | {"strategy": s.name}
        row |= net_overlap([r for p in net["plans"] for r in p["routes"]])
        rows.append(row)
        print(json.dumps(row, ensure_ascii=False), flush=True)
    base = rows[-1]                 # 本番（ours）を基準にする
    for r in rows:
        r["newly_served_vs_ours_%"] = round(r["people_newly_served"] / base["people_newly_served"] * 100 - 100, 1)
        r["wait_vs_ours_%"] = round(r["mean_wait_min"] / base["mean_wait_min"] * 100 - 100, 1)
    out = {"max_copy": P.MAX_COPY, "variants": rows,
           "note": "ours (production): the 70% copy rule counts a GTFS line's UP and DOWN route_ids as one line; "
                   "copy_per_direction: the previous rule, UP and DOWN counted as separate routes"}
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "variant_copy_merged.json").write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    return out


def main() -> None:
    import sys
    sys.stdout.reconfigure(encoding="utf-8")
    if sys.argv[1:2] == ["variant"]:
        variant([float(x) for x in sys.argv[2:]] or [0.5])
        return
    if sys.argv[1:2] == ["copy_merged"]:
        variant_copy_merged()
        return
    from . import p4_plan as P
    from . import p4_stations as ST
    feats = json.loads(ROUTES_GEOJSON.read_text(encoding="utf-8"))["features"]
    g, xy = DATA.road_digraph()
    node_ids = np.array(list(xy))
    tree = cKDTree(np.array([xy[n] for n in node_ids]))
    stops = C.stops()
    existing = DATA.to_utm(stops.stop_lon.to_numpy(), stops.stop_lat.to_numpy())
    rt = C.routes()
    short_of = dict(zip(rt.route_id, rt.route_short_name.astype(str), strict=True))
    line_of = {k: line_name(v) for k, v in short_of.items()}
    pop = P.outside_as_served(DATA.load_population(), DATA.to_utm_geom(ST.delhi_boundary()))
    weights = pop["pop"].where(~pop.served, 0.0).to_numpy()
    df, covers, used = _route_rows(feats, g, tree, node_ids, existing, line_of, short_of, pop, weights)
    summary = _summary(df, covers, used, weights)
    OUT.mkdir(parents=True, exist_ok=True)
    df.to_csv(OUT / "route_overlap.csv", index=False)
    (OUT / "overlap_summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps({k: v for k, v in summary.items() if k != "notes"}, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
