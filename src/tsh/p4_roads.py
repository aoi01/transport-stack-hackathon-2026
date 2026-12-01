"""問題4: フィーダーバスが使ってよい道（片側 6 m より広い道）の判定。

デリー全体の道幅の公的なデータは無い。OpenStreetMap の道幅（width）は距離の 0.5%、車線（lanes）は 10% にしか
入っていない（Rajiv Chowk 周り 3.5 km、2026-12-01）。そこで根拠の強い順に 3 段階で決める（classify）:

  1. measured  : Papli AI の道幅の実測（Delhi Transport Stack「Delhi Road: Static Data」、約 7.7 万地点）が
                 その道に MIN_PAPLI_POINTS 点以上ある → 中央値が 19.7 ft（6 m）以上なら可、未満なら不可
  2. bus_route : 実測が無く、今の DTC / クラスターバスの路線（GTFS の shapes）が通る道 → 可（12 m バスが実際に走る）
  3. osm_major / osm_lanes / osm_minor : どちらも無い → OSM の幹線（trunk / primary / secondary とランプ）か
                 車線 4 以上なら可、それ以外（三次・住宅地の道など）は不可

Papli のデータの注意:
  - 座標は画像の URL（.../image/<緯度>/<経度>/<id>）の方を使う。lat / long の列は行がずれている
    （近い地点どうしの道幅の相関が lat/long で 0.42、URL の座標で 0.98）
  - 道幅は 25 ft（7.6 m）付近で頭打ち。走った道の片側の幅を測っているとみなす。空欄（26%）は使わない

使い方: python -m tsh.p4_roads → data/processed_v2/p4/roads.parquet、results/p4/roads_summary.json
"""
from __future__ import annotations

import ast
import json
import sys

import numpy as np
import pandas as pd

from . import common as C

OSM_GRAPH = C.ROOT / "data/raw/osm/delhi_drive.graphml"
PAPLI = C.ROOT / "data/raw/papli_road/Data Layer 04_Road.xlsb"
OUT = C.PROCESSED / "p4"
RESULTS = C.RESULTS / "p4"
UTM = "EPSG:32643"           # UTM 43N（デリー）
MIN_WIDTH_FT = 6 / 0.3048    # 片側 6 m = 19.69 ft
MIN_PAPLI_POINTS = 3
PAPLI_MAX_DIST_M = 15
MAJOR = {"motorway", "trunk", "primary", "secondary"}
MAJOR |= {f"{h}_link" for h in list(MAJOR)}
MIN_LANES = 4


def _as_list(v) -> list[str]:
    """OSM のタグは 1 つの値か、簡略化でまとめた道では ['a', 'b'] のようなリスト（文字列のこともある）。"""
    if isinstance(v, list):
        return [str(x) for x in v]
    if v is None or (isinstance(v, float) and np.isnan(v)):
        return []
    s = str(v)
    if s.startswith("["):
        try:
            return [str(x) for x in ast.literal_eval(s)]
        except (ValueError, SyntaxError):
            return [s]
    return [s]


def _max_lanes(v) -> float:
    nums = []
    for x in _as_list(v):
        try:
            nums.append(float(str(x).split(";")[0]))
        except ValueError:
            continue
    return max(nums) if nums else np.nan


def classify(edges: pd.DataFrame) -> pd.DataFrame:
    """道ごとの判定。edges: highway, lanes, papli_ft, papli_n, bus。eligible と reason を足して返す。"""
    measured = edges.papli_n.fillna(0) >= MIN_PAPLI_POINTS
    major = edges.highway.map(lambda h: any(x in MAJOR for x in _as_list(h)))
    lanes = edges.lanes.map(_max_lanes) >= MIN_LANES
    bus = edges.bus.fillna(False).astype(bool)
    reason = np.select(
        [measured, bus, major, lanes],
        ["measured", "bus_route", "osm_major", "osm_lanes"], default="osm_minor")
    eligible = np.where(measured, edges.papli_ft >= MIN_WIDTH_FT, reason != "osm_minor")
    return edges.assign(eligible=eligible.astype(bool), reason=reason)


def papli_points(raw: pd.DataFrame) -> pd.DataFrame:
    """Papli の表 → 地点（lat, lon, width_ft）。座標は画像の URL から取り、道幅の空欄は落とす。"""
    m = raw.image_url.astype(str).str.extract(r"/image/(-?[\d.]+)/(-?[\d.]+)/").astype(float)
    out = pd.DataFrame({"lat": m[0], "lon": m[1], "width_ft": raw.road_width_ft})
    return out.dropna().reset_index(drop=True)


def papli_per_edge(points: pd.DataFrame, max_dist_m: float = PAPLI_MAX_DIST_M) -> pd.DataFrame:
    """地点 → 道ごとの道幅の中央値と点の数。points: edge（道の番号）, width_ft, dist_m（道までの距離）。"""
    p = points[points.dist_m <= max_dist_m]
    g = p.groupby("edge").width_ft
    return pd.DataFrame({"papli_ft": g.median(), "papli_n": g.size()})


def _bus_edges(G, gtfs_dir) -> set:
    """今のバスの路線（GTFS の shapes）が通る道。shape の点を 25 m ごとに取り、近い道（20 m 以内）に当てる。"""
    import osmnx as ox
    sh = pd.read_csv(gtfs_dir / "shapes.txt")
    sh = sh.sort_values(["shape_id", "shape_pt_sequence"])
    pts = sh.iloc[::2]                       # shapes の点はおよそ 10〜15 m 間隔なので 1 つおき
    import geopandas as gpd
    g = gpd.GeoDataFrame(geometry=gpd.points_from_xy(pts.shape_pt_lon, pts.shape_pt_lat), crs="EPSG:4326").to_crs(UTM)
    edges, dist = ox.distance.nearest_edges(G, g.geometry.x.to_numpy(), g.geometry.y.to_numpy(), return_dist=True)
    return {tuple(e) for e, d in zip(edges, dist, strict=True) if d <= 20}


def build() -> tuple[pd.DataFrame, dict]:
    import geopandas as gpd
    import osmnx as ox
    G = ox.project_graph(ox.load_graphml(OSM_GRAPH), to_crs=UTM)
    e = ox.graph_to_gdfs(G, nodes=False).reset_index()
    raw = pd.read_excel(PAPLI, engine="pyxlsb")
    pts = papli_points(raw)
    g = gpd.GeoDataFrame(pts, geometry=gpd.points_from_xy(pts.lon, pts.lat), crs="EPSG:4326").to_crs(UTM)
    near, dist = ox.distance.nearest_edges(G, g.geometry.x.to_numpy(), g.geometry.y.to_numpy(), return_dist=True)
    idx = {(u, v, k): i for i, (u, v, k) in enumerate(zip(e.u, e.v, e.key, strict=True))}
    pe = papli_per_edge(pd.DataFrame({"edge": [idx[tuple(x)] for x in near], "width_ft": pts.width_ft,
                                      "dist_m": dist}))
    bus = _bus_edges(G, C.GTFS)
    e = e.join(pe, how="left")
    e["bus"] = [(u, v, k) in bus for u, v, k in zip(e.u, e.v, e.key, strict=True)]
    e = classify(e.assign(lanes=e.get("lanes", np.nan)))
    km = e.groupby("reason").length.sum() / 1000
    ok_km = e[e.eligible].groupby("reason").length.sum() / 1000
    summary = {
        "edges": int(len(e)), "km_total": round(float(e.length.sum() / 1000)),
        "km_by_reason": {k: round(float(v)) for k, v in km.items()},
        "km_eligible_by_reason": {k: round(float(v)) for k, v in ok_km.items()},
        "km_eligible": round(float(e[e.eligible].length.sum() / 1000)),
        "papli_points_used": int(pe.papli_n.sum()), "papli_edges": int((pe.papli_n >= MIN_PAPLI_POINTS).sum()),
        "measured_edges_wide_%": round(float((e[e.reason == "measured"].papli_ft >= MIN_WIDTH_FT).mean() * 100), 1),
    }
    # 実測と OSM の分類の答え合わせ: 実測のある道で、OSM の分類だけで決めたら当たったか
    m = e[e.reason == "measured"].copy()
    m_osm = classify(m.assign(papli_n=0, bus=False))
    agree = (m_osm.eligible == m.eligible)
    summary["osm_rule_vs_measured_agree_%"] = round(float(agree.mean() * 100), 1)
    summary["osm_rule_false_ok_%"] = round(float(((m_osm.eligible) & (~m.eligible)).mean() * 100), 1)
    return e, summary


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    e, summary = build()
    print(json.dumps(summary, ensure_ascii=False, indent=1), flush=True)
    OUT.mkdir(parents=True, exist_ok=True)
    RESULTS.mkdir(parents=True, exist_ok=True)
    (RESULTS / "roads_summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=1), encoding="utf-8")
    cols = ["u", "v", "key", "length", "highway", "lanes", "papli_ft", "papli_n", "bus", "eligible", "reason",
            "geometry"]
    out = e[[c for c in cols if c in e]].copy()
    # OSM の簡略化した道はタグがリストになるので、文字列にしてから保存する
    for c in ("highway", "lanes"):
        if c in out:
            out[c] = out[c].map(lambda v: None if v is None or (isinstance(v, float) and np.isnan(v)) else str(v))
    out.to_parquet(OUT / "roads.parquet", index=False)


if __name__ == "__main__":
    main()
