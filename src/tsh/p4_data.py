"""問題4: 計画に使うデータの読み込み（人口、使ってよい道の網、道を通る既存の路線、駅の時間帯ごとの需要）。"""
from __future__ import annotations

import geopandas as gpd
import networkx as nx
import numpy as np
import pandas as pd
from scipy.spatial import cKDTree

from . import common as C
from . import p4_routes as R

UTM = "EPSG:32643"
WORLDPOP = C.ROOT / "data/raw/worldpop/ind_pop_2025_CN_100m_R2025A_v1.tif"
POP_CACHE = C.PROCESSED / "p4" / "pop_delhi.parquet"
ROADS = C.PROCESSED / "p4" / "roads.parquet"


def to_utm(lon, lat) -> np.ndarray:
    g = gpd.GeoSeries(gpd.points_from_xy(lon, lat), crs="EPSG:4326").to_crs(UTM)
    return np.c_[g.x.to_numpy(), g.y.to_numpy()]


def load_population() -> pd.DataFrame:
    """デリーの範囲の 100 m のマス（x, y, pop）と、既存のバス停から 400 m 以内か（served）。WorldPop 2025。"""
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


def routes_on_edges(e: gpd.GeoDataFrame) -> list[set]:
    """道ごとに、そこを通る既存のバスの路線（GTFS の shapes を 20 m 以内の道に当てる）。e と同じ並び。"""
    import shapely
    sh = pd.read_csv(C.GTFS / "shapes.txt").sort_values(["shape_id", "shape_pt_sequence"]).iloc[::2]
    trips = pd.read_csv(C.GTFS / "trips.txt", usecols=["route_id", "shape_id"]).drop_duplicates("shape_id")
    sh = sh.merge(trips, on="shape_id")
    pts = gpd.GeoSeries(gpd.points_from_xy(sh.shape_pt_lon, sh.shape_pt_lat), crs="EPSG:4326").to_crs(UTM)
    pi, ei = shapely.STRtree(e.geometry.to_numpy()).query_nearest(pts.to_numpy(), max_distance=20)
    out: list[set] = [set() for _ in range(len(e))]
    route_ids = sh.route_id.astype(str).to_numpy()
    for p, k in zip(pi, ei, strict=True):
        out[k].add(route_ids[p])
    return out


def road_graph() -> tuple[nx.Graph, dict]:
    """使ってよい道だけの、向きを持たない網（一方通行は無視する。技術ノートに書く）と、節点の座標。
    道には長さ、既存のバスが走るか（bus）、そこを通る既存の路線（routes）を持たせる。"""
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
    return g, xy


def hourly_demand(stop_ids: list[int]) -> pd.DataFrame:
    """駅 × 時の入場 + 出場（平日の平均）。index = 時、columns = 駅の stop_id。"""
    from . import metro as M
    from . import metro_estimate as E
    gtfs = M.load_gtfs()
    ff, _, _ = E.load_inputs(gtfs)
    ent, ext = E.weekday_margins(ff, stop_ids)
    return ent + ext
