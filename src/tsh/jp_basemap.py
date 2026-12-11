"""デモの下地の地図（OpenStreetMap から作るベクタの地図）。docs/jp/basemap.js に書く（中身は JSON。file:// でも読めるよう window.JP_BASEMAP に入れる）。

claude.ai のアーティファクトの中やオフラインでは、外の地図タイルの画像が読めない。そこで、OSM から
主な道路（motorway〜tertiary、大きさが許せば residential・unclassified）、鉄道、川・水面・海岸線、公園を取り、
5〜10 m の許容で単純化し、座標を小数 5 桁に丸めて JSON にする。駅の名前は S12（国土数値情報）から付ける。

basemap.js は OpenStreetMap のデータから作った派生データベースなので、ODbL 1.0 に従う
（© OpenStreetMap contributors。https://www.openstreetmap.org/copyright）。

  python -m tsh.jp_basemap     （PYTHONPATH=src。道路は data/jp/raw/osm_drive.graphml を使い、鉄道と水は Overpass から取る）
"""
from __future__ import annotations

import json
import os
import sys

import numpy as np

from . import jp_data as D

OUT = D.ROOT / "docs" / "jp" / "basemap.js"      # file:// でも読めるよう JSON を window.JP_BASEMAP に入れた .js
ROAD_CLASS = {"motorway": 0, "motorway_link": 0, "trunk": 0, "trunk_link": 0, "primary": 1, "primary_link": 1,
              "secondary": 2, "secondary_link": 2, "tertiary": 3, "tertiary_link": 3,
              "residential": 4, "unclassified": 4, "living_street": 4}
TOL_M = {0: 8.0, 1: 8.0, 2: 8.0, 3: 8.0, 4: 10.0}
LIMIT_BYTES = 6_000_000


def _ll(coords) -> list:
    return [[round(x, 5), round(y, 5)] for x, y in coords]


_TF = None


def _tf():
    global _TF
    if _TF is None:
        from pyproj import Transformer
        _TF = (Transformer.from_crs(D.CRS_LL, D.CRS_M, always_xy=True), Transformer.from_crs(D.CRS_M, D.CRS_LL, always_xy=True))
    return _TF


def _simplify_m(geom, tol_m: float):
    """経緯度の形を、平面直角座標で tol_m の許容で単純化して経緯度に戻す。"""
    import shapely
    f, b = _tf()
    gm = shapely.transform(geom, lambda x, y: f.transform(x, y), interleaved=False)
    return shapely.transform(gm.simplify(tol_m, preserve_topology=False), lambda x, y: b.transform(x, y), interleaved=False)


def _lines(geom) -> list:
    if geom is None or geom.is_empty:
        return []
    t = geom.geom_type
    if t == "LineString":
        return [_ll(geom.coords)]
    if t in ("MultiLineString", "GeometryCollection"):
        return [x for g in geom.geoms for x in _lines(g)]
    if t == "Polygon":
        return [_ll(geom.exterior.coords)]
    if t == "MultiPolygon":
        return [_ll(p.exterior.coords) for p in geom.geoms]
    return []


def roads(G, include_minor: bool) -> dict[int, list]:
    """道路の線を種類ごとに。同じ 2 点の往復（一方通行でない道の 2 本の辺）は 1 本にする。"""
    from shapely import LineString
    out: dict[int, list] = {}
    seen = set()
    for u, v, d in G.edges(data=True):
        hw = d.get("highway")
        hw = hw[0] if isinstance(hw, list) else hw
        c = ROAD_CLASS.get(hw)
        if c is None or (c == 4 and not include_minor):
            continue
        key = (min(u, v), max(u, v), round(float(d.get("length", 0)), 0), c)
        if key in seen:
            continue
        seen.add(key)
        g = d.get("geometry") or LineString([(G.nodes[u]["x"], G.nodes[u]["y"]), (G.nodes[v]["x"], G.nodes[v]["y"])])
        out.setdefault(c, []).extend(_lines(_simplify_m(g, TOL_M[c])))
    return out


def features(area) -> dict:
    """鉄道・川・水面・海岸線・公園（Overpass）。"""
    import osmnx as ox
    ox.settings.use_cache = True
    ox.settings.cache_folder = str(D.RAW / "osm_cache")
    ox.settings.overpass_url = os.environ.get("TSH_OVERPASS_URL", "https://overpass-api.de/api")
    ox.settings.requests_timeout = 600
    ox.settings.overpass_rate_limit = False
    ox.settings.max_query_area_size = 400_000_000
    poly = area.buffer(0.01)
    tags = {"railway": ["rail", "subway", "light_rail", "monorail", "narrow_gauge"],
            "natural": ["water", "coastline"], "waterway": ["river", "canal"],
            "leisure": ["park"]}
    gdf = ox.features_from_polygon(poly, tags)
    out = {"rail": [], "water_line": [], "water_area": [], "coast": [], "park": []}
    for row in gdf.itertuples():
        g = row.geometry
        rw = getattr(row, "railway", None)
        if isinstance(rw, str) and rw in tags["railway"] and g.geom_type in ("LineString", "MultiLineString"):
            if str(getattr(row, "tunnel", "") or "") in ("yes", "building_passage") and rw != "subway":
                pass
            out["rail"].extend(_lines(_simplify_m(g, 8.0)))
            continue
        nat = getattr(row, "natural", None)
        if nat == "coastline":
            out["coast"].extend(_lines(_simplify_m(g.intersection(poly), 10.0)))
        elif nat == "water" and g.geom_type in ("Polygon", "MultiPolygon"):
            if _area_m2(g) >= 2_000:
                out["water_area"].extend(_lines(_simplify_m(g.intersection(poly), 10.0)))
        elif getattr(row, "waterway", None) in ("river", "canal") and g.geom_type in ("LineString", "MultiLineString"):
            out["water_line"].extend(_lines(_simplify_m(g, 10.0)))
        elif getattr(row, "leisure", None) == "park" and g.geom_type in ("Polygon", "MultiPolygon"):
            if _area_m2(g) >= 20_000:
                out["park"].extend(_lines(_simplify_m(g.intersection(poly), 10.0)))
    return out


def _area_m2(g) -> float:
    import shapely
    f, _ = _tf()
    return shapely.transform(g, lambda x, y: f.transform(x, y), interleaved=False).area


def rail_n02(area) -> list:
    """OSM の鉄道が取れないときの代わり: 国土数値情報 N02（鉄道、CC BY 4.0）。"""
    import geopandas as gpd
    g = gpd.read_file(f"zip://{D.RAW / 'N02-23_GML.zip'}!UTF-8/N02-23_RailroadSection.geojson")
    g = g[g.intersects(area.buffer(0.01))]
    return [x for geom in g.geometry for x in _lines(_simplify_m(geom, 8.0))]


def build() -> dict:
    import osmnx as ox
    _, area = D.boundary()
    G = ox.load_graphml(D.RAW / "osm_drive.graphml")
    try:
        feats = features(area)
        feats["features_source"] = "OSM（Overpass）"
    except Exception as e:                      # noqa: BLE001  Overpass が使えないとき
        print("OSM の鉄道・水が取れなかった:", type(e).__name__, str(e)[:200])
        feats = {"rail": rail_n02(area), "water_line": [], "water_area": [], "coast": [], "park": [],
                 "features_source": "鉄道は国土数値情報 N02（OSM の Overpass が使えなかったため）。水・公園なし"}
    st = D.stations(area)
    stations = [[round(r.lon, 5), round(r.lat, 5), r.name] for r in st.itertuples()]
    for minor in (True, False):
        rd = roads(G, minor)
        data = {"attribution": "© OpenStreetMap contributors (ODbL 1.0)。駅名は国土数値情報 S12（CC BY 4.0）",
                "license": "ODbL 1.0（OpenStreetMap から作った派生データベース）",
                "roads": {str(k): v for k, v in sorted(rd.items())}, **feats, "stations": stations,
                "minor_roads": minor}
        s = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
        if len(s.encode()) <= LIMIT_BYTES or not minor:
            break
    OUT.write_text("window.JP_BASEMAP = " + s + ";\n", encoding="utf-8")
    counts = {k: (sum(len(x) for x in v.values()) if isinstance(v, dict) else len(v)) for k, v in data.items()
              if isinstance(v, (list, dict))}
    print(f"書いた: {OUT} {len(s.encode()) / 1e6:.2f} MB、細い道 {'あり' if data['minor_roads'] else 'なし'}", counts)
    return data


if __name__ == "__main__":
    build()
    sys.exit(0)
