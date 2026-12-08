"""問題4: カバーできていない人（デリー市内、今どのバス停からも 400 m より遠い人）が、なぜカバーできないかを段に分ける。

段（上から順に当てはめ、先に当てはまった段に数える）:
  1_chosen                        今の計画（results/p4/feeder_routes.geojson のバス停）から 400 m 以内
  2_candidate_not_chosen          候補の路線（本番と同じ作り方、4,857 本）のどれかでカバーできるが選ばれていない（台数）
  3_reachable_road_no_candidate   駅から片道 7 km 以内で行けて戻れる「使ってよい道」から 400 m 以内だが、そこを通る候補が無い
  4_eligible_road_too_far_from_metro  「使ってよい道」から 400 m 以内だが、どの候補駅からも片道 7 km 以内で行けない
  5_only_narrow_roads             400 m 以内に道はあるが、使ってよい道（車道 12 m 以上とみなした道）が無い
  6_no_road_in_data               400 m 以内に道（OSM）が 1 本も無い

使い方: python -m tsh.p4_uncovered        → results/p4/uncovered/summary.json、docs/img/p4_uncovered.png、
                                            data/processed_v2/p4_uncovered/uncovered_cells.parquet（新しい置き場）
        python -m tsh.p4_uncovered map    → 地図だけ描き直す（parquet から）
"""
from __future__ import annotations

import json
import sys

import numpy as np
import pandas as pd

from . import common as C

OUT = C.RESULTS / "p4" / "uncovered"
CELLS = C.PROCESSED / "p4_maxcov_oneway" / "uncovered_cells.parquet"   # カバー最大化の版の置き場（main は p4_uncovered/）
IMG = C.ROOT / "docs" / "img" / "p4_uncovered.png"
LAYERS = ("1_chosen", "2_candidate_not_chosen", "3_reachable_road_no_candidate",
          "4_eligible_road_too_far_from_metro", "5_only_narrow_roads", "6_no_road_in_data")
LABELS = {
    "1_chosen": "① covered by our plan",
    "2_candidate_not_chosen": "② a candidate covers it, not chosen (500 buses)",
    "3_reachable_road_no_candidate": "③ reachable usable road, no candidate passes",
    "4_eligible_road_too_far_from_metro": "④ usable road, not reachable ≤ 7 km from a metro",
    "5_only_narrow_roads": "⑤ only narrow roads (< 12 m assumed)",
    "6_no_road_in_data": "⑥ no road in the data within 400 m",
}
COLORS = {"1_chosen": "#1b9e77", "2_candidate_not_chosen": "#7570b3", "3_reachable_road_no_candidate": "#e7298a",
          "4_eligible_road_too_far_from_metro": "#d95f02", "5_only_narrow_roads": "#bdbdbd",
          "6_no_road_in_data": "#666666"}
METRO_BINS = [0, 2, 4, 7, 10, 99]


def assign_layers(unserved: np.ndarray, masks: list[np.ndarray]) -> np.ndarray:
    """masks は LAYERS[:-1] の順の条件（True = その段に当てはまる）。上から順に当てはめ、どれにも当たらない
    未カバーのマスは最後の段。未カバーでないマスは空文字。"""
    if len(masks) != len(LAYERS) - 1:
        raise ValueError(f"masks は {len(LAYERS) - 1} 個（{len(masks)} 個が渡された）")
    out = np.full(len(unserved), "", dtype=object)
    rest = np.asarray(unserved, bool).copy()
    for name, m in zip(LAYERS, [*masks, np.ones(len(unserved), bool)], strict=True):
        sel = rest & np.asarray(m, bool)
        out[sel] = name
        rest &= ~sel
    return out


def summarize(df: pd.DataFrame) -> dict:
    """df: layer, pop, metro_km（最寄りの候補駅までの直線 km）、road_reason / road_highway（⑤ だけ）。"""
    tot = float(df["pop"].sum())
    layers = {}
    for name in LAYERS:
        g = df[df.layer == name]
        layers[name] = {
            "people": round(float(g["pop"].sum())), "share_%": round(100 * float(g["pop"].sum()) / tot, 2),
            "cells": len(g), "median_metro_km": round(float(g.metro_km.median()), 2) if len(g) else None,
            "people_by_metro_km": g.groupby(pd.cut(g.metro_km, METRO_BINS), observed=False)["pop"].sum()
            .round().astype(int).rename(str).to_dict()}
    narrow = df[df.layer == "5_only_narrow_roads"]
    return {"unserved_in_delhi": round(tot), "layers": layers,
            "narrow_by_reason": narrow.groupby("road_reason")["pop"].sum().round().astype(int)
            .sort_values(ascending=False).to_dict(),
            "narrow_by_highway": narrow.groupby("road_highway")["pop"].sum().round().astype(int)
            .sort_values(ascending=False).head(8).to_dict()}


def _near(tree, xy: np.ndarray, r: float) -> tuple[np.ndarray, np.ndarray]:
    """点ごとに、r m 以内に図形があるか、あればいちばん近い図形の番号（無ければ -1）。"""
    import shapely
    idx = tree.query_nearest(shapely.points(xy), max_distance=r, all_matches=False)
    hit = np.zeros(len(xy), bool)
    which = np.full(len(xy), -1)
    hit[idx[0]] = True
    which[idx[0]] = idx[1]
    return hit, which


def build_cells() -> tuple[pd.DataFrame, dict]:
    import networkx as nx
    import shapely
    from scipy.spatial import cKDTree

    from . import p4_data as DATA
    from . import p4_plan as P
    from . import p4_routes as R

    ctx = P.load_context()
    s = P.Strategy()
    pop = ctx.pop
    un = (~pop.served.to_numpy()) & pop.in_delhi.to_numpy() & (pop["pop"].to_numpy() > 0)
    xy = np.c_[pop.x.to_numpy(), pop.y.to_numpy()]

    fr = json.loads((C.RESULTS / "p4" / "feeder_routes.geojson").read_text(encoding="utf-8"))
    raw = [f["properties"]["stops"] for f in fr["features"]]
    stops = np.vstack([np.asarray(json.loads(x) if isinstance(x, str) else x, float) for x in raw])
    chosen = cKDTree(DATA.to_utm(stops[:, 0], stops[:, 1])).query(xy, k=1)[0] <= R.WALK_M

    stations = list(P.candidate_stations(ctx, s).itertuples())
    g = P._graph(ctx, s)
    cand = np.zeros(len(pop), bool)
    reach_nodes: set = set()
    st_rows = []
    for k, st in enumerate(stations):
        p = P.plan_station(ctx, st, s, keep_candidates=True)
        for c in p.get("candidates", []):
            cand[c["gcov"]] = True
        st_rows.append({"station": st.stop_name, "n_cand": len(p.get("candidates", [])),
                        "reason": p.get("reason", "")})
        sx, sy = DATA.to_utm([st.stop_lon], [st.stop_lat])[0]
        d, i = ctx.tree.query([sx, sy], k=1)
        if d <= R.START_RADIUS_M:          # 駅から片道 7 km 以内で行けて、駅へ戻れる節点
            o = ctx.node_ids[i]
            dist = nx.single_source_dijkstra_path_length(g, o, cutoff=R.MAX_M, weight="length")
            back, _ = R.back_dist(g, o, R.MAX_M)
            reach_nodes |= {n for n in dist if n in back}
        print(f"[stations] {k + 1}/{len(stations)} {st.stop_name}", flush=True)

    roads = DATA.load_roads(getattr(ctx, "oneway_6m", True))   # 計画と同じ道の判定（一方通行は車道 6 m）
    elig = roads[roads.eligible.astype(bool)]
    reach = elig[elig.u.isin(reach_nodes) & elig.v.isin(reach_nodes)]
    uxy = xy[un]
    near_reach, _ = _near(shapely.STRtree(reach.geometry.values), uxy, R.WALK_M)
    near_elig, _ = _near(shapely.STRtree(elig.geometry.values), uxy, R.WALK_M)
    near_any, which = _near(shapely.STRtree(roads.geometry.values), uxy, R.WALK_M)

    layer = assign_layers(np.ones(len(uxy), bool), [chosen[un], cand[un], near_reach, near_elig, near_any])
    sxy = np.array([DATA.to_utm([st.stop_lon], [st.stop_lat])[0] for st in stations])
    df = pd.DataFrame({"layer": layer, "pop": pop["pop"].to_numpy(float)[un], "x": uxy[:, 0], "y": uxy[:, 1]})
    df["metro_km"] = cKDTree(sxy).query(uxy, k=1)[0] / 1000
    narrow = df.layer.eq("5_only_narrow_roads").to_numpy()
    df["road_reason"] = None
    df["road_highway"] = None
    df.loc[narrow, "road_reason"] = roads.reason.to_numpy()[which[narrow]]
    df.loc[narrow, "road_highway"] = roads.highway.astype(str).to_numpy()[which[narrow]]
    sr = pd.DataFrame(st_rows)
    extra = {"candidate_stations": len(sr), "stations_with_no_candidate": int((sr.n_cand == 0).sum()),
             "no_candidate_reasons": sr[sr.n_cand == 0].reason.str.replace(r"（最寄り \d+ m）", "", regex=True)
             .value_counts().to_dict()}
    return df, extra


def draw_map(df: pd.DataFrame, path=IMG) -> None:
    import geopandas as gpd
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.patches import Patch

    from . import p4_data as DATA
    from . import p4_stations as ST

    fig, ax = plt.subplots(figsize=(10, 11), dpi=150)
    boundary = gpd.GeoSeries([DATA.to_utm_geom(ST.delhi_boundary())])
    boundary.boundary.plot(ax=ax, color="#333333", linewidth=0.6, zorder=1)
    for name in reversed(LAYERS):              # 小さい段を上に
        g = df[df.layer == name]
        ax.scatter(g.x, g.y, s=0.6, marker="s", c=COLORS[name], linewidths=0, zorder=2 if name[0] in "56" else 3)
    fr = gpd.read_file(C.RESULTS / "p4" / "feeder_routes.geojson").to_crs(DATA.UTM)
    fr.plot(ax=ax, color="#0b3d2e", linewidth=0.5, zorder=4)
    tot = df["pop"].sum()
    handles = [Patch(color=COLORS[n], label=f"{LABELS[n]} — {df[df.layer == n]['pop'].sum() / 1e3:,.0f}k "
                                            f"({100 * df[df.layer == n]['pop'].sum() / tot:.1f}%)")
               for n in LAYERS]
    handles.append(Patch(color="#0b3d2e", label="our feeder routes"))
    ax.legend(handles=handles, loc="lower left", fontsize=7.5, frameon=True, framealpha=0.9)
    ax.set_title(f"Why are people still > 400 m from a bus stop? Delhi, {tot / 1e6:.2f} million people "
                 "(WorldPop 2025, 100 m cells)", fontsize=10)
    ax.set_axis_off()
    ax.set_aspect("equal")
    path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(path, bbox_inches="tight")
    plt.close(fig)


def main(argv: list[str] | None = None) -> None:
    args = sys.argv[1:] if argv is None else argv
    sys.stdout.reconfigure(encoding="utf-8")
    if args[:1] == ["map"]:
        draw_map(pd.read_parquet(CELLS))
        print("map →", IMG)
        return
    df, extra = build_cells()
    CELLS.parent.mkdir(parents=True, exist_ok=True)
    df.to_parquet(CELLS)
    s = summarize(df) | {"stations": extra}
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "summary.json").write_text(json.dumps(s, ensure_ascii=False, indent=1), encoding="utf-8")
    draw_map(df)
    print(json.dumps(s, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
