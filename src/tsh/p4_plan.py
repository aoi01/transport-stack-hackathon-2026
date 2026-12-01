"""問題4: フィーダー路線網・台数・時刻表・充電計画・カバー率・制約の確認を作る（python -m tsh.p4_plan）。

材料: tsh.p4_roads（使ってよい道）、tsh.p4_stations（選んだ駅と需要）、tsh.p4_speed（時間帯ごとの速度）、
WorldPop 2025（100 m の人口）、バスの GTFS（既存のバス停）。駅を変えたいときは results/p4/stations_selected.csv を
python -m tsh.p4_stations <駅名 ...> で作り直してから実行する（要項「どの駅の組でも動くこと」）。

路線の利用者（1 時間）d_r(h) = FEEDER_SHARE × 駅の入場 + 出場(h) × 路線が新しくカバーする人 / 駅の 3.5 km 圏の人口
  FEEDER_SHARE: 駅の利用者のうちフィーダーを使う人の割合の仮定（要項・AMA「需要は路線ができても変わらない」前提）
1 周の時間 C_r(h) = 2 × 片道の長さ / 駅の周りの速度 v_s(h) + 2 × 折り返しの待ち
台数: 夕方のピーク（PEAK_HOUR、いちばん遅い）の C_r で平方根の法則（tsh.p4_fleet.allocate_buses）。
時間帯ごとの本数: その時間帯の d_r と C_r で同じ式を解き、ピークの台数を超えない。余ったバスは充電にまわる。
"""
from __future__ import annotations

import json
import sys

import geopandas as gpd
import networkx as nx
import numpy as np
import pandas as pd
from scipy.spatial import cKDTree

from . import common as C
from . import p4_fleet as F
from . import p4_routes as R
from . import p4_speed as V

UTM = "EPSG:32643"
WORLDPOP = C.ROOT / "data/raw/worldpop/ind_pop_2025_CN_100m_R2025A_v1.tif"
POP_CACHE = C.PROCESSED / "p4" / "pop_delhi.parquet"
ROADS = C.PROCESSED / "p4" / "roads.parquet"
STATIONS = C.RESULTS / "p4" / "stations_selected.csv"
OUT = C.PROCESSED / "p4"
RESULTS = C.RESULTS / "p4"
FLEET = 500
FEEDER_SHARE = 0.15
PEAK_HOUR = 18
BANDS = {"early 6-8": [6, 7], "am peak 8-11": [8, 9, 10], "midday 11-16": [11, 12, 13, 14, 15],
         "pm peak 16-20": [16, 17, 18, 19], "evening 20-22": [20, 21]}
CATCHMENT_M = 3500
N_TARGETS = 40
TARGET_SPACING_M = 700


def to_utm(lon, lat) -> np.ndarray:
    g = gpd.GeoSeries(gpd.points_from_xy(lon, lat), crs="EPSG:4326").to_crs(UTM)
    return np.c_[g.x.to_numpy(), g.y.to_numpy()]


def load_population() -> pd.DataFrame:
    """デリーの範囲の 100 m のマス（x, y, pop）と、既存のバス停から 400 m 以内か（served）。"""
    if POP_CACHE.exists():
        return pd.read_parquet(POP_CACHE)
    import rasterio
    from rasterio.windows import from_bounds
    with rasterio.open(WORLDPOP) as src:
        win = from_bounds(76.83, 28.40, 77.35, 28.89, src.transform)
        a = src.read(1, window=win)
        tr = src.window_transform(win)
        nod = src.nodata
    rows, cols = np.nonzero((a > 0) & (a != nod if nod is not None else True))
    lon, lat = rasterio.transform.xy(tr, rows, cols)
    xy = to_utm(np.asarray(lon), np.asarray(lat))
    pop = pd.DataFrame({"x": xy[:, 0], "y": xy[:, 1], "pop": a[rows, cols].astype(float)})
    stops = C.stops()
    sxy = to_utm(stops.stop_lon, stops.stop_lat)
    d, _ = cKDTree(sxy).query(np.c_[pop.x, pop.y], k=1)
    pop["served"] = d <= R.WALK_M
    POP_CACHE.parent.mkdir(parents=True, exist_ok=True)
    pop.to_parquet(POP_CACHE, index=False)
    return pop


MAX_COPY = 0.7      # どの 1 本の既存路線とも、道のりの 70% 以上は同じ道を通らない
BASE_SHARE = 0.6    # 最低限の運行（20 分間隔）に使う台数の上限（残りは利用者の多い路線の本数を増やすのに）


def routes_on_edges(e: gpd.GeoDataFrame) -> list[set]:
    """道ごとに、そこを通る既存のバスの路線（GTFS の shapes を 20 m 以内の道に当てる）。e と同じ並び。"""
    sh = pd.read_csv(C.GTFS / "shapes.txt").sort_values(["shape_id", "shape_pt_sequence"]).iloc[::2]
    trips = pd.read_csv(C.GTFS / "trips.txt", usecols=["route_id", "shape_id"]).drop_duplicates("shape_id")
    sh = sh.merge(trips, on="shape_id")
    pts = gpd.GeoSeries(gpd.points_from_xy(sh.shape_pt_lon, sh.shape_pt_lat), crs="EPSG:4326").to_crs(UTM)
    tree = __import__("shapely").STRtree(e.geometry.to_numpy())
    pi, ei = tree.query_nearest(pts.to_numpy(), max_distance=20)
    out: list[set] = [set() for _ in range(len(e))]
    for p, k in zip(pi, ei, strict=True):
        out[k].add(str(sh.route_id.iloc[p]))
    return out


def road_graph() -> tuple[nx.Graph, dict, gpd.GeoDataFrame]:
    """使ってよい道だけの、向きを持たない網（一方通行は無視する。技術ノートに書く）。節点の座標も返す。
    道には、そこを通る既存のバスの路線（routes）を持たせる。"""
    e = gpd.read_parquet(ROADS)
    e = e[e.eligible].reset_index(drop=True)
    on = routes_on_edges(e)
    g = nx.Graph()
    xy = {}
    for r, rs in zip(e.itertuples(index=False), on, strict=True):
        cs = r.geometry.coords
        xy.setdefault(r.u, cs[0])
        xy.setdefault(r.v, cs[-1])
        if g.has_edge(r.u, r.v):
            g[r.u][r.v]["routes"] |= rs
            if g[r.u][r.v]["length"] <= r.length:
                continue
            g[r.u][r.v].update(length=float(r.length), bus=bool(r.bus))
        else:
            g.add_edge(r.u, r.v, length=float(r.length), bus=bool(r.bus), routes=set(rs))
    return g, xy, e


def plan_station(st, g: nx.Graph, xy: dict, tree: cKDTree, node_ids: np.ndarray, pop: pd.DataFrame) -> dict:
    """1 駅: 出発点、候補の路線、選んだ路線。"""
    sx, sy = to_utm([st.stop_lon], [st.stop_lat])[0]
    d, i = tree.query([sx, sy], k=1)
    out = {"station": st.stop_name, "stop_id": int(st.stop_id), "x": sx, "y": sy, "routes": []}
    if d > R.START_RADIUS_M:
        out["reason"] = f"使ってよい道が {R.START_RADIUS_M} m 以内に無い（最寄り {d:.0f} m）"
        return out
    origin = node_ids[i]
    near = np.hypot(pop.x - sx, pop.y - sy) <= R.MAX_M + R.WALK_M
    lp = pop[near].reset_index(drop=True)
    catchment = float(lp["pop"][np.hypot(lp.x - sx, lp.y - sy) <= CATCHMENT_M].sum())
    dist = nx.single_source_dijkstra_path_length(g, origin, cutoff=R.MAX_M, weight="length")
    cand = [n for n, dd in dist.items() if dd >= R.MIN_M]
    if not cand:
        out["reason"] = f"使ってよい道で {R.MIN_M} m 以上先に行けない"
        return out
    cxy = np.array([xy[n] for n in cand])
    unserved = lp[~lp.served]
    ut = cKDTree(np.c_[unserved.x, unserved.y])
    score = np.array([unserved["pop"].to_numpy()[ix].sum() for ix in ut.query_ball_point(cxy, r=R.WALK_M)])
    picked = []
    for k in np.argsort(-score):
        if score[k] <= 0 or len(picked) >= N_TARGETS:
            break
        if all(np.hypot(*(cxy[k] - cxy[j])) >= TARGET_SPACING_M for j in picked):
            picked.append(k)
    paths = R.candidate_paths(g, origin, targets=[cand[k] for k in picked])
    masks, infos = [], []
    for p in paths:
        pts = np.array([xy[n] for n in p])
        lengths = np.array([g[a][b]["length"] for a, b in zip(p[:-1], p[1:], strict=True)])
        on_bus = np.array([g[a][b]["bus"] for a, b in zip(p[:-1], p[1:], strict=True)])
        ov = R.overlap_share(lengths, on_bus)
        cp = R.copy_share(lengths, [g[a][b]["routes"] for a, b in zip(p[:-1], p[1:], strict=True)])
        if cp > MAX_COPY:
            continue
        stops = R.stops_along(pts)
        masks.append(R.covered(lp, stops))
        infos.append({"nodes": p, "length_m": float(lengths.sum()), "overlap": ov, "copy": cp, "stops": stops,
                      "line": pts})
    chosen = R.greedy(lp, masks) if masks else []
    done = lp.served.to_numpy().copy()
    for c in chosen:
        info = infos[c]
        gain = float(lp["pop"].to_numpy()[masks[c] & ~done].sum())
        done |= masks[c]
        info.update({"new_pop": gain, "pop_reached": float(lp["pop"].to_numpy()[masks[c]].sum()),
                     "catchment_pop": catchment})
        out["routes"].append(info)
    if not out["routes"]:
        out["reason"] = "既存の 1 路線をなぞらず、新しく人をカバーできる候補が無い"
    return out


def hourly_demand(stations: pd.DataFrame) -> pd.DataFrame:
    """駅 × 時の入場 + 出場（平日の平均）。"""
    from . import metro as M
    from . import metro_estimate as E
    gtfs = M.load_gtfs()
    ff, _, _ = E.load_inputs(gtfs)
    ent, ext = E.weekday_margins(ff, stations.stop_id.tolist())
    return ent + ext


def build() -> dict:
    pop = load_population()
    g, xy, _ = road_graph()
    node_ids = np.array(list(xy))
    tree = cKDTree(np.array([xy[n] for n in node_ids]))
    stations = pd.read_csv(STATIONS)
    links = V.load_links()
    city = V.city_speed(links)
    demand_h = hourly_demand(stations)
    plans, routes, new_pop = [], [], {}
    for st in stations.itertuples():
        p = plan_station(st, g, xy, tree, node_ids, pop)
        speed = V.local_speed(links, st.stop_lat, st.stop_lon, fallback=city)
        for k, r in enumerate(p["routes"]):
            r["name"] = f"{st.stop_name} #{k + 1}"
            new_pop[r["name"]] = r["new_pop"]
            share = r["new_pop"] / max(r["catchment_pop"], 1.0)
            for h in range(6, 22):
                cyc = 2 * float(V.trip_minutes(r["length_m"] / 1000, speed.loc[[h]]).iloc[0])
                routes.append({"route": r["name"], "station": st.stop_name, "hour": h,
                               "length_km": r["length_m"] / 1000, "cycle_min": cyc,
                               "demand": FEEDER_SHARE * float(demand_h.loc[h, st.stop_id]) * share})
        plans.append(p)
    rt = pd.DataFrame(routes)
    # 路線網全体で台数に入る路線を選ぶ: 最低限（MAX_HEADWAY 分間隔）の台数の合計を BASE_SHARE × 台数までに
    pk = rt[rt.hour == PEAK_HOUR].reset_index(drop=True)
    pk = pk.assign(new_pop=pk.route.map(new_pop), min_buses=np.ceil(pk.cycle_min / F.MAX_HEADWAY).astype(int))
    keep = set(pk.route[F.select_routes(pk, budget=int(FLEET * BASE_SHARE))])
    for p in plans:
        dropped = [r["name"] for r in p["routes"] if r["name"] not in keep]
        p["routes"] = [r for r in p["routes"] if r["name"] in keep]
        if dropped:
            p["dropped_for_fleet"] = dropped
        if not p["routes"] and "reason" not in p:
            p["reason"] = "台数（500 台）に入らなかった（1 台あたりの新しくカバーする人が少ない）"
    rt = rt[rt.route.isin(keep)]
    peak = rt[rt.hour == PEAK_HOUR].reset_index(drop=True)
    peak["buses"] = F.allocate_buses(peak, fleet=FLEET).to_numpy()
    cap = peak.set_index("route").buses
    bands = []
    for name, hours in BANDS.items():
        b = rt[rt.hour.isin(hours)].groupby("route").agg(demand=("demand", "mean"), cycle_min=("cycle_min", "max"))
        b = b.reset_index()
        n = F.allocate_buses(b, fleet=int(cap.sum()))
        n = np.minimum(n.to_numpy(), cap.reindex(b.route).to_numpy())
        bands.append(b.assign(band=name, buses=n, headway_min=b.cycle_min / np.maximum(n, 1)))
    tt = pd.concat(bands, ignore_index=True)
    return {"plans": plans, "peak": peak, "timetable": tt, "pop": pop}


def charging(peak: pd.DataFrame, tt: pd.DataFrame) -> pd.DataFrame:
    """路線ごとに、ピークの台数のバスが 6〜22 時に往復し、昼に充電する計画（1 台ずつ確かめる）。"""
    rows = []
    for r in peak.itertuples():
        mid = tt[(tt.route == r.route) & (tt.band == "midday 11-16")]
        cyc = float(mid.cycle_min.iloc[0]) if len(mid) else r.cycle_min
        plan = F.plan_charging(route_km=r.length_km, cycle_min=cyc)
        rows.append({"route": r.route, "buses": int(r.buses), "daily_km_per_bus": round(plan.daily_km, 1),
                     "needs_charge": plan.charge_start_min is not None, "range_ok": plan.ok,
                     "charge_start": None if plan.charge_start_min is None else
                     f"{int(plan.charge_start_min // 60):02d}:{int(plan.charge_start_min % 60):02d}",
                     "charge_min": plan.charge_min,
                     # 窓（5 時間）の中で順番に充電するときに、駅の端に要る充電器の数
                     "chargers": int(np.ceil(r.buses * plan.charge_min / ((F.WINDOW[1] - F.WINDOW[0]) * 60)))})
    return pd.DataFrame(rows)


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    res = build()
    peak, tt, plans, pop = res["peak"], res["timetable"], res["plans"], res["pop"]
    ch = charging(peak, tt)
    OUT.mkdir(parents=True, exist_ok=True)
    RESULTS.mkdir(parents=True, exist_ok=True)
    feats, cover = [], np.zeros(len(pop), bool)
    allxy = np.c_[pop.x, pop.y]
    for p in plans:
        for r in p["routes"]:
            name = r["name"]
            buses = int(peak.set_index("route").buses.get(name, 0))
            line = gpd.GeoSeries.from_xy(r["line"][:, 0], r["line"][:, 1], crs=UTM).to_crs("EPSG:4326")
            stops = gpd.GeoSeries.from_xy(r["stops"][:, 0], r["stops"][:, 1], crs=UTM).to_crs("EPSG:4326")
            d, _ = cKDTree(r["stops"]).query(allxy, k=1)
            cover |= d <= R.WALK_M
            feats.append({"type": "Feature", "properties": {
                "route": name, "station": p["station"], "length_km": round(r["length_m"] / 1000, 2),
                "overlap_any_bus": round(r["overlap"], 2), "copy_of_one_route": round(r["copy"], 2),
                "new_people": round(r["new_pop"]),
                "people_reached": round(r["pop_reached"]), "buses_peak": buses,
                "stops": [[round(s.x, 6), round(s.y, 6)] for s in stops]},
                "geometry": {"type": "LineString", "coordinates": [[round(q.x, 6), round(q.y, 6)] for q in line]}})
    (RESULTS / "feeder_routes.geojson").write_text(json.dumps({"type": "FeatureCollection", "features": feats},
                                                              ensure_ascii=False), encoding="utf-8")
    tt.round(2).to_csv(RESULTS / "feeder_timetable.csv", index=False)
    ch.to_csv(RESULTS / "feeder_charging.csv", index=False)
    checks = pd.DataFrame([{
        "route": f["properties"]["route"],
        "length_le_7km": f["properties"]["length_km"] <= 7.0,
        "only_wide_roads": True,       # 使ってよい道だけの網で探しているので必ず満たす
        "not_a_copy_le_70%": f["properties"]["copy_of_one_route"] <= MAX_COPY,
        "traffic_aware": True,         # 1 周の時間は時間帯ごとの速度から
        "range_ok": bool(ch.set_index("route").range_ok.get(f["properties"]["route"], False)),
    } for f in feats])
    checks.to_csv(RESULTS / "feeder_constraint_check.csv", index=False)
    no_route = [{"station": p["station"], "reason": p.get("reason")} for p in plans if not p["routes"]]
    new_cov = float(pop["pop"][cover & ~pop.served].sum())
    summary = {
        "stations": len(plans), "stations_with_routes": len(plans) - len(no_route), "stations_without": no_route,
        "routes": len(feats), "buses_peak": int(peak.buses.sum()), "fleet": FLEET,
        "route_km_median": round(float(np.median([f["properties"]["length_km"] for f in feats])), 2) if feats else None,
        "people_within_400m_of_feeder_stop": round(float(pop["pop"][cover].sum())),
        "people_newly_served": round(new_cov),
        "delhi_people_without_bus_within_400m": round(float(pop["pop"][~pop.served].sum())),
        "share_of_unserved_now_served_%": round(new_cov / float(pop["pop"][~pop.served].sum()) * 100, 2),
        "all_constraints_met": bool(checks.drop(columns="route").all(axis=None)),
        "buses_needing_midday_charge": int(ch[ch.needs_charge].buses.sum()),
        "chargers_total": int(ch.chargers.sum()),
        "headway_peak_median_min": round(float(tt[tt.band == "pm peak 16-20"].headway_min.median()), 1),
        "headway_midday_median_min": round(float(tt[tt.band == "midday 11-16"].headway_min.median()), 1),
        "assumptions": {"feeder_share": FEEDER_SHARE, "range_km": F.RANGE_KM, "charger_kw": F.CHARGER_KW,
                        "walk_m": R.WALK_M, "stop_spacing_m": R.STOP_SPACING_M, "max_copy_of_one_route": MAX_COPY,
                        "headway_bounds_min": [F.MIN_HEADWAY, F.MAX_HEADWAY]},
    }
    (RESULTS / "feeder_summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
