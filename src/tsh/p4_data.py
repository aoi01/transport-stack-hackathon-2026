"""問題4: 計画に使うデータの読み込み（人口、使ってよい道の網（一方通行の向きつき）、道を通る既存の路線、
駅の時間帯ごとの需要、車庫の位置）。"""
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
# カバー最大化の版（exp/p4-max-coverage）の新しいキャッシュの置き場。ほかの版の置き場（p4, p4_final_merge,
# p4_route_speed など）は読むだけにし、この版が書くものはすべてここへ（docs/p4_max_coverage.md）
MAXCOV = C.PROCESSED / "p4_maxcov_oneway"


def prefer(name: str, old) -> object:
    """この版の置き場（MAXCOV / name）にあればそれを、無ければ前の置き場 old を読む。"""
    new = MAXCOV / name
    return new if new.exists() else old


POP_CACHE = C.PROCESSED / "p4" / "pop_delhi.parquet"     # 読むだけ（無ければ MAXCOV に作る）
ROADS = prefer("roads.parquet", C.PROCESSED / "p4" / "roads.parquet")
# 一方通行の道は車道 6 m でよいとした道の表（feat/p4-final-oneway が作ったもの。読むだけ）。
# python -m tsh.p4_oneway roads で作る。docs/p4_oneway_experiment.md
ROADS_ONEWAY = C.PROCESSED / "p4_final_oneway" / "roads.parquet"


def to_utm(lon, lat) -> np.ndarray:
    g = gpd.GeoSeries(gpd.points_from_xy(lon, lat), crs="EPSG:4326").to_crs(UTM)
    return np.c_[g.x.to_numpy(), g.y.to_numpy()]


def to_utm_geom(geom):
    """緯度経度の図形（shapely）を UTM に。"""
    return gpd.GeoSeries([geom], crs="EPSG:4326").to_crs(UTM).iloc[0]


def load_population() -> pd.DataFrame:
    """デリーの範囲の 100 m のマス（x, y, pop）と、既存のバス停から 400 m 以内か（served）。WorldPop 2025。"""
    path = prefer("pop_delhi.parquet", POP_CACHE)
    if path.exists():
        return pd.read_parquet(path)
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
    MAXCOV.mkdir(parents=True, exist_ok=True)
    pop.to_parquet(MAXCOV / "pop_delhi.parquet", index=False)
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


def _merge_edge(g: nx.Graph, a, b, length: float, bus: bool, rs: set, **attrs) -> None:
    """同じ 2 点を結ぶ道が複数あれば、短い方の長さ・bus を使い、通る既存の路線は合わせる。"""
    if g.has_edge(a, b):
        g[a][b]["routes"] |= rs
        if g[a][b]["length"] > length:
            g[a][b].update(length=length, bus=bus, **attrs)
    else:
        g.add_edge(a, b, length=length, bus=bus, routes=set(rs), **attrs)


def directed_edges(e: pd.DataFrame) -> pd.DataFrame:
    """向きを持つ網に入れる道（OSM の drive の網では、通ってよい向きにだけ u → v の道がある）。
    使ってよい道に加え、その逆向きの道も OSM にあれば入れる（道幅は道そのものの性質で、向きによらない。
    向きで変わるのはバスの GPS・路線という「広い」とする証拠の方なので、どちらかの向きが広ければ両方を使う）。
    elig = その向きの道そのものが使ってよい道か（向きを持たない網は、これまでどおり elig の道だけで作る）。"""
    ok = e[e.eligible]
    pairs = set(zip(ok.u, ok.v, strict=True))
    rev = np.fromiter(((v, u) in pairs for u, v in zip(e.u, e.v, strict=True)), bool, count=len(e))
    return e[e.eligible.to_numpy() | rev].assign(elig=lambda d: d.eligible.astype(bool)).reset_index(drop=True)


def load_roads(oneway_6m: bool = True) -> gpd.GeoDataFrame:
    """道の表。oneway_6m=True（この版の本番）: 一方通行の道は車道 6 m（OSM の車線 2 以上など）で使ってよいとした
    判定（ROADS_ONEWAY の eligible）。False: 今までの判定（両方向の道と同じ「片側 6 m」。比べる版 no_oneway_6m）。"""
    if not ROADS_ONEWAY.exists():
        raise FileNotFoundError(f"{ROADS_ONEWAY} が無い。先に python -m tsh.p4_oneway roads")
    e = gpd.read_parquet(ROADS_ONEWAY)
    if not oneway_6m:
        e = e.assign(eligible=e.eligible_base, reason=e.reason_base)
    return e


def road_digraph(oneway_6m: bool = True) -> tuple[nx.DiGraph, dict]:
    """使ってよい道だけの、向きを持つ網（一方通行は逆に走らない）と、節点の座標。
    道には長さ、既存のバスが走るか（bus）、そこを通る既存の路線（routes）、その向き自体が使ってよい道か（elig）。
    oneway_6m: load_roads を見る。"""
    e = directed_edges(load_roads(oneway_6m))
    on = routes_on_edges(e)
    g = nx.DiGraph()
    xy = {}
    for r, rs in zip(e.itertuples(index=False), on, strict=True):
        cs = r.geometry.coords
        xy.setdefault(r.u, cs[0])
        xy.setdefault(r.v, cs[-1])
        _merge_edge(g, r.u, r.v, float(r.length), bool(r.bus), rs, elig=bool(r.elig))
    return g, xy


def undirected(dg: nx.DiGraph) -> nx.Graph:
    """向きを持つ網から、これまでの向きを持たない網（一方通行を無視する。比べるため）を作る。"""
    g = nx.Graph()
    g.add_nodes_from(dg.nodes)
    for a, b, d in dg.edges(data=True):
        if d.get("elig", True):
            _merge_edge(g, a, b, d["length"], d["bus"], d["routes"])
    return g


def road_graph(oneway_6m: bool = True) -> tuple[nx.Graph, dict]:
    """使ってよい道だけの、向きを持たない網（一方通行は無視する）と、節点の座標。前の版との比較用。"""
    dg, xy = road_digraph(oneway_6m)
    return undirected(dg), xy


def hourly_demand(stop_ids: list[int]) -> pd.DataFrame:
    """駅 × 時の入場 + 出場（平日の平均）。index = 時、columns = 駅の stop_id。"""
    from . import metro as M
    from . import metro_estimate as E
    gtfs = M.load_gtfs()
    ff, _, _ = E.load_inputs(gtfs)
    ent, ext = E.weekday_margins(ff, stop_ids)
    return ent + ext


DEPOT_EXCLUDE = ("metro", "dmrc", "train", "ordinance", "supply", "crossing", "x-ing")


def depot_stops(stops: pd.DataFrame) -> pd.DataFrame:
    """GTFS の停留所のうち、バスの車庫（名前に Depot を含む。地下鉄の車両基地・軍の倉庫・「車庫前の交差点」は除く）。"""
    name = stops.stop_name.str.lower()
    keep = name.str.contains("depot") & ~name.str.contains("|".join(DEPOT_EXCLUDE))
    return stops[keep]


def depot_xy() -> np.ndarray:
    """バスの車庫の座標（UTM）。"""
    d = depot_stops(C.stops())
    return to_utm(d.stop_lon.to_numpy(), d.stop_lat.to_numpy())
