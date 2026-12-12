"""日本版（横浜市）駅フィーダー EV バス: オープンデータを読み、計画の材料を作る。

トークン不要のデータだけで動く（v1）。生データは data/jp/raw/、展開は data/jp/ex/、作った表は data/jp/processed/。
data/ は .gitignore 済み（生データはコミットしない）。

  python -m tsh.jp_data download   → 国土数値情報・e-Stat・GTFS（CC0）・OSM・標高タイルを取る
  python -m tsh.jp_data build      → 計画の材料（駅・バス停・人口・道の網と幅員・標高）を作る

使うデータ（出典と時点は SOURCES。デモと docs/jp_method_ja.md にも同じ表を出す）:
  国土数値情報 S12（駅別乗降客数 2025 年版。最新の数字は 2024 年度）、N13（道路 2024。幅員区分）、
  P11（バス停留所 2022）、N07（バスルート 2022。既存の系統との重なりに使う）、N03（行政区域 2026）、
  e-Stat 2020 年国勢調査 250 m メッシュ人口、国土地理院 標高タイル（dem5a、無ければ dem10b）、
  OpenStreetMap（osmnx）、GTFS データリポジトリ「レイディアントシティ横濱」（CC0）。
  公共交通オープンデータセンターの基本ライセンスのデータは、環境変数 ODPT_TOKEN があるときだけ使う（v1 は未使用）。
"""
from __future__ import annotations

import io
import json
import math
import os
import sys
import zipfile
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
JP = ROOT / "data" / "jp"
RAW = JP / "raw"
EX = JP / "ex"
PROC = JP / "processed"
DEM_DIR = RAW / "dem"

CITY = "横浜市"
# 計算を区に絞るとき（例: TSH_JP_WARDS=旭区,泉区,瀬谷区）。空なら市全体
WARDS = [w for w in os.environ.get("TSH_JP_WARDS", "").split(",") if w]
CRS_M = "EPSG:6677"        # 平面直角座標系 第 IX 系（JGD2011。神奈川県）。距離を m で測る
CRS_LL = "EPSG:4326"

KSJ = "https://nlftp.mlit.go.jp/ksj/gml/data"
SOURCES = [
    # (キー, 名前, URL, 時点, ライセンス)
    ("S12", "国土数値情報 駅別乗降客数（S12-25）", f"{KSJ}/S12/S12-25/S12-25_GML.zip",
     "2025 年版（乗降客数は 2024 年度が最新）", "CC BY 4.0（国土交通省）"),
    ("N13_5339", "国土数値情報 道路（N13-24、1 次メッシュ 5339）", f"{KSJ}/N13/N13-24/N13-24_5339_GEOJSON.zip",
     "2024 年（電子国土基本図の道路中心線と幅員区分）", "CC BY 4.0（国土交通省）"),
    ("N13_5239", "国土数値情報 道路（N13-24、1 次メッシュ 5239）", f"{KSJ}/N13/N13-24/N13-24_5239_GEOJSON.zip",
     "2024 年", "CC BY 4.0（国土交通省）"),
    ("P11", "国土数値情報 バス停留所（P11-22、神奈川県）", f"{KSJ}/P11/P11-22/P11-22_14_GML.zip",
     "2022 年度（概ね 2022 年 8 月時点）", "CC BY 4.0（国土交通省）"),
    ("N07", "国土数値情報 バスルート（N07-22、神奈川県）", f"{KSJ}/N07/N07-22/N07-22_14_GML.zip",
     "2022 年度（概ね 2022 年 8 月時点）", "CC BY 4.0（国土交通省）"),
    ("N03", "国土数値情報 行政区域（N03-2026、神奈川県）", f"{KSJ}/N03/N03-2026/N03-20260101_14_GML.zip",
     "2026 年 1 月 1 日時点", "CC BY 4.0（国土交通省）"),
    ("POP_5339", "e-Stat 2020 年国勢調査 250 m メッシュ人口（5339）",
     "https://www.e-stat.go.jp/gis/statmap-search/data?statsId=T001142&code=5339&downloadType=2",
     "2020 年 10 月 1 日", "政府標準利用規約 2.0（CC BY 4.0 互換。出典: 総務省統計局）"),
    ("POP_5239", "e-Stat 2020 年国勢調査 250 m メッシュ人口（5239）",
     "https://www.e-stat.go.jp/gis/statmap-search/data?statsId=T001142&code=5239&downloadType=2",
     "2020 年 10 月 1 日", "政府標準利用規約 2.0（出典: 総務省統計局）"),
    ("GTFS_RC", "GTFS データリポジトリ「レイディアントシティ横濱」",
     "https://api.gtfs-data.jp/v2/organizations/daishinto/feeds/Radiant-City/files/feed.zip",
     "取得日のフィード", "CC0 1.0"),
    ("DEM", "国土地理院 標高タイル（dem5a_png、欠けは dem10b_png）",
     "https://cyberjapandata.gsi.go.jp/xyz/dem5a_png/{z}/{x}/{y}.png", "取得日のタイル",
     "国土地理院コンテンツ利用規約（出典の明示で利用可）"),
    ("OSM", "OpenStreetMap（osmnx で取得）", "https://www.openstreetmap.org/", "取得日",
     "ODbL 1.0（© OpenStreetMap contributors）。basemap.json は OSM から作った派生データベース"),
    ("ODPT_YOKOHAMA", "公共交通オープンデータセンター 横浜市交通局 バス GTFS-JP（停留所ごとの朝の本数に使用）",
     "https://www.odpt.org/", "2026-11-01〜2027-10-31 のダイヤ",
     "公共交通オープンデータ基本ライセンス（出典: 公共交通オープンデータセンター）"),
]
RAW_FILES = {"S12": "S12-25_GML.zip", "N13_5339": "N13-24_5339_GEOJSON.zip", "N13_5239": "N13-24_5239_GEOJSON.zip",
             "P11": "P11-22_14_GML.zip", "N07": "N07-22_14_GML.zip", "N03": "N03-20260101_14_GML.zip",
             "POP_5339": "estat_T001142_5339.zip", "POP_5239": "estat_T001142_5239.zip",
             "GTFS_RC": "gtfs_radiant_city.zip"}

# N13 の幅員区分（コードリスト「幅員区分種別コード」）
WIDTH_CLASS = {1: "3m未満", 2: "3-5.5m", 3: "5.5-13m", 4: "13-19.5m", 5: "19.5m以上", 6: "不明"}
WIDTH_MIN_M = {1: 0.0, 2: 3.0, 3: 5.5, 4: 13.0, 5: 19.5}   # 区分の下限（m）


# ---------------------------------------------------------------- 地域メッシュ

def mesh250_bounds(code: str | int) -> tuple[float, float, float, float]:
    """250 m メッシュ（5 次メッシュ、10 桁）のコード → (西経度, 南緯度, 東経度, 北緯度)。

    1 次: 緯度 40 分 × 経度 1 度、2 次: 8 × 8 分割、3 次: 10 × 10 分割、4 次（500 m）と 5 次（250 m）は 2 × 2 分割で、
    4・5 次の数字は 1 = 南西、2 = 南東、3 = 北西、4 = 北東。"""
    s = str(code)
    if len(s) != 10:
        raise ValueError(f"250 m メッシュのコードは 10 桁: {s}")
    lat = int(s[0:2]) / 1.5
    lon = int(s[2:4]) + 100.0
    dlat, dlon = 2 / 3, 1.0
    dlat, dlon = dlat / 8, dlon / 8
    lat += int(s[4]) * dlat
    lon += int(s[5]) * dlon
    dlat, dlon = dlat / 10, dlon / 10
    lat += int(s[6]) * dlat
    lon += int(s[7]) * dlon
    for q in (s[8], s[9]):
        dlat, dlon = dlat / 2, dlon / 2
        q = int(q)
        if q in (3, 4):
            lat += dlat
        if q in (2, 4):
            lon += dlon
    return lon, lat, lon + dlon, lat + dlat


# ---------------------------------------------------------------- 標高タイル

def decode_dem_png(rgb: np.ndarray) -> np.ndarray:
    """地理院の標高タイル（PNG）の画素 → 標高（m）。x = 2^16 R + 2^8 G + B、x < 2^23 なら 0.01 x、
    x > 2^23 なら 0.01 (x − 2^24)、x = 2^23 は無効（NaN）。"""
    r, g, b = (rgb[..., i].astype(np.int64) for i in range(3))
    x = r * 65536 + g * 256 + b
    h = np.where(x < 2 ** 23, x, x - 2 ** 24).astype(float) * 0.01
    h[x == 2 ** 23] = np.nan
    return h


def lonlat_to_tile(lon: float, lat: float, z: int) -> tuple[float, float]:
    n = 2 ** z
    x = (lon + 180.0) / 360.0 * n
    y = (1 - math.asinh(math.tan(math.radians(lat))) / math.pi) / 2 * n
    return x, y


DEM_Z = 15


def _fetch_tile(kind: str, z: int, x: int, y: int) -> np.ndarray | None:
    import requests
    from PIL import Image
    p = DEM_DIR / kind / f"{z}_{x}_{y}.png"
    if p.exists():
        if p.stat().st_size == 0:
            return None
        return np.asarray(Image.open(p).convert("RGB"))
    p.parent.mkdir(parents=True, exist_ok=True)
    r = requests.get(f"https://cyberjapandata.gsi.go.jp/xyz/{kind}/{z}/{x}/{y}.png", timeout=30,
                     headers={"User-Agent": "tsh-jp-feeder/0.1"})
    if r.status_code == 404:
        p.write_bytes(b"")
        return None
    r.raise_for_status()
    p.write_bytes(r.content)
    return np.asarray(Image.open(io.BytesIO(r.content)).convert("RGB"))


def elevation(lon: np.ndarray, lat: np.ndarray, z: int = DEM_Z) -> tuple[np.ndarray, dict]:
    """点ごとの標高（m）。dem5a（5 m メッシュ、航空レーザー）を引き、無効の画素は dem10b で埋める。"""
    tx, ty = lonlat_to_tile_arr(np.asarray(lon), np.asarray(lat), z)
    ix, iy = np.floor(tx).astype(int), np.floor(ty).astype(int)
    px = np.clip(((tx - ix) * 256).astype(int), 0, 255)
    py = np.clip(((ty - iy) * 256).astype(int), 0, 255)
    out = np.full(len(tx), np.nan)
    src = np.zeros(len(tx), int)
    tiles = pd.DataFrame({"x": ix, "y": iy}).drop_duplicates().to_numpy()
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(8) as ex:
        a = dict(zip(map(tuple, tiles), ex.map(lambda t: _fetch_tile("dem5a_png", z, *t), tiles)))
    for t, img in a.items():
        m = (ix == t[0]) & (iy == t[1])
        if img is not None:
            out[m] = decode_dem_png(img)[py[m], px[m]]
            src[m] = 5
    miss = np.isnan(out)
    if miss.any():
        tiles_b = pd.DataFrame({"x": ix[miss], "y": iy[miss]}).drop_duplicates().to_numpy()
        with ThreadPoolExecutor(8) as ex:
            b = dict(zip(map(tuple, tiles_b), ex.map(lambda t: _fetch_tile("dem10b_png", z, *t), tiles_b)))
        for t, img in b.items():
            m = miss & (ix == t[0]) & (iy == t[1])
            if img is not None:
                out[m] = decode_dem_png(img)[py[m], px[m]]
                src[m] = 10
    return out, {"tiles_dem5a": len(tiles), "share_dem5a": float((src == 5).mean()),
                 "share_dem10b": float((src == 10).mean()), "share_missing": float(np.isnan(out).mean())}


def lonlat_to_tile_arr(lon: np.ndarray, lat: np.ndarray, z: int) -> tuple[np.ndarray, np.ndarray]:
    n = 2 ** z
    x = (lon + 180.0) / 360.0 * n
    y = (1 - np.arcsinh(np.tan(np.radians(lat))) / np.pi) / 2 * n
    return x, y


# ---------------------------------------------------------------- 読み込み

def _ex(key: str) -> Path:
    return EX / RAW_FILES[key].removesuffix(".zip")


def boundary():
    """横浜市（または TSH_JP_WARDS の区）の境界。区ごとの行（ward, geometry）と、まとめた 1 つの形を返す。"""
    import geopandas as gpd
    g = gpd.read_file(next(_ex("N03").rglob("*.geojson")))
    g = g[g["N03_004"] == CITY]
    if WARDS:
        g = g[g["N03_005"].isin(WARDS)]
    wards = g.dissolve("N03_005").reset_index()[["N03_005", "N03_007", "geometry"]]
    wards.columns = ["ward", "code", "geometry"]
    return wards, wards.union_all()


# 国勢調査 250 m メッシュ（T001142）の年齢の列: 0〜14 歳、15〜64 歳、65 歳以上、75 歳以上
AGE_COLS = {"T001142004": "age0_14", "T001142010": "age15_64", "T001142019": "age65p", "T001142022": "age75p"}


def mesh_population(area) -> pd.DataFrame:
    """250 m メッシュの人口（2020 年国勢調査の総数と年齢 3 区分・75 歳以上）。area（経緯度の形）に中心が入るものだけ。
    秘匿（*）は 0。"""
    from shapely import points
    rows = []
    for key in ("POP_5339", "POP_5239"):
        f = next(_ex(key).glob("*.txt"))
        d = pd.read_csv(f, encoding="cp932", skiprows=[1], dtype=str)
        rows.append(d[["KEY_CODE", "T001142001", *AGE_COLS]])
    d = pd.concat(rows)
    d["pop"] = pd.to_numeric(d["T001142001"], errors="coerce").fillna(0.0)
    for col, name in AGE_COLS.items():
        d[name] = pd.to_numeric(d[col], errors="coerce").fillna(0.0)
    d = d.drop(columns=list(AGE_COLS))
    b = np.array([mesh250_bounds(k) for k in d["KEY_CODE"]])
    d["lon"], d["lat"] = (b[:, 0] + b[:, 2]) / 2, (b[:, 1] + b[:, 3]) / 2
    d["w"], d["s"], d["e"], d["n"] = b[:, 0], b[:, 1], b[:, 2], b[:, 3]
    inside = area.contains(points(d["lon"].to_numpy(), d["lat"].to_numpy()))
    return d[inside].drop(columns="T001142001").rename(columns={"KEY_CODE": "mesh"}).reset_index(drop=True)


# S12 の「乗降客数」は、横浜市営地下鉄（運営会社が「横浜市」）の駅だけ、乗車人員（乗る人だけ）の数が入っている。
# 例：中川 8,466 人/日 = 横浜市統計書の令和 6 年度の乗車人員 3,090,040 人 ÷ 365 日、岸根公園 5,963 = 2,176,332 ÷ 365。
# ほかの事業者は乗る人と降りる人の和（JR 東日本は乗車人員の 2 倍。例：小机 18,506 = 2 × 9,253）。
# そのため横浜市営地下鉄の行は 2 倍して乗降にそろえる（2026-12-12 まではそのままで、地下鉄の駅の利用を半分に数えていた）。
BOARDINGS_ONLY = ("横浜市",)


def group_riders(grp: pd.DataFrame, years: list) -> tuple | None:
    """1 つの駅（同じグループコードの行）の乗降客数: 最新の年度の、重複コード = 1 かつデータ有無 = 1 の行の和。
    運営会社（S12_002）が BOARDINGS_ONLY で始まる行は乗車人員なので 2 倍する。返り値 (年度, 乗降, 2 倍にした行があるか)。"""
    for y, dup, has, num in sorted(years, reverse=True):
        rows = grp[(grp[dup].astype(str) == "1") & (grp[has].astype(str) == "1")]
        v = pd.to_numeric(rows[num], errors="coerce")
        ok = v.notna()
        if ok.any():
            board = rows["S12_002"].astype(str).str.startswith(BOARDINGS_ONLY)
            k = pd.Series(np.where(board, 2.0, 1.0), index=rows.index)
            return y, float((v * k)[ok].sum()), bool((board & ok).any())
    return None


def stations(area) -> pd.DataFrame:
    """駅（S12）。同じグループコードの駅（300 m 以内・同名）を 1 つにまとめ、乗降客数は最新の年度（2024 → 2023 …）の
    データのある行の和（S12 は複数路線の駅で中心に近い 1 行にだけ数字を入れる「重複コード」があるので、
    重複コード = 1（記載あり）の行だけ足す）。横浜市営地下鉄の行は乗車人員なので 2 倍する（BOARDINGS_ONLY）。"""
    import geopandas as gpd
    g = gpd.read_file(next(_ex("S12").rglob("UTF-8/*.geojson")))
    g = g.to_crs(CRS_LL)
    # 年度ごとの列: 重複コード、データ有無、備考、乗降客数 が 4 列ずつ（2011 年度 = S12_006..009）
    years = []
    for k in range(6, 200, 4):
        cols = [f"S12_{k:03d}", f"S12_{k + 1:03d}", f"S12_{k + 3:03d}"]
        if all(c in g.columns for c in cols):
            years.append((2011 + (k - 6) // 4, *cols))
    c = g.geometry.to_crs(CRS_M).centroid.to_crs(CRS_LL)
    g["lon"], g["lat"] = c.x, c.y
    from shapely import points
    g = g[area.buffer(0.003).contains(points(g["lon"].to_numpy(), g["lat"].to_numpy()))].copy()
    out = []
    for gid, grp in g.groupby("S12_001g"):
        best = group_riders(grp, years)
        out.append({"station_id": gid, "name": grp["S12_001"].iloc[0],
                    "operators": "・".join(sorted(set(grp["S12_002"]))), "lines": "・".join(sorted(set(grp["S12_003"]))),
                    "lon": float(grp["lon"].mean()), "lat": float(grp["lat"].mean()),
                    "riders": best[1] if best else 0.0, "riders_year": best[0] if best else None,
                    "boardings_doubled": best[2] if best else False})
    d = pd.DataFrame(out)
    inside = area.contains(points(d["lon"].to_numpy(), d["lat"].to_numpy()))
    return d[inside].reset_index(drop=True)


def _ksj_xml(path: Path):
    """国土数値情報の GML を読む。返り値: (点 id → (経度, 緯度), 線 id → 座標の配列 (経度, 緯度), 地物の要素の列)。
    名前空間は版で違う（gml 3.2 / 3.2.1）ので、タグの末尾だけで見る。"""
    import xml.etree.ElementTree as ET
    root = ET.parse(path).getroot()
    tail = lambda e: e.tag.rsplit("}", 1)[-1]          # noqa: E731
    gid = lambda e: next((v for k, v in e.attrib.items() if k.endswith("id")), None)   # noqa: E731
    pts, curves, feats = {}, {}, []
    for e in root:
        t = tail(e)
        if t == "Point":
            pos = next(x for x in e.iter() if tail(x) == "pos").text.split()
            pts[gid(e)] = (float(pos[1]), float(pos[0]))
        elif t == "Curve":
            v = np.array(" ".join(x.text for x in e.iter() if tail(x) == "posList").split(), float).reshape(-1, 2)
            curves[gid(e)] = v[:, ::-1]
        elif t not in ("description", "boundedBy"):
            feats.append(e)
    return pts, curves, feats, tail


def _href(e) -> str:
    return next((v for k, v in e.attrib.items() if k.endswith("href")), "").lstrip("#")


def bus_stops_p11(area) -> pd.DataFrame:
    """P11 のバス停。名前・事業者・系統（「|」区切り）・区分（1 民間、2 公営、3 コミュニティ、4 デマンド、5 その他）。
    デマンドバス（4）だけの停留所は「いつでも乗れるバス停」ではないので demand_only = True（遠さの計算から外す）。"""
    pts, _, feats, tail = _ksj_xml(next(_ex("P11").rglob("P11-22_14.xml")))
    rows = []
    for e in feats:
        if tail(e) != "BusStop":
            continue
        rec = {"name": None, "operator": None, "routes": [], "classes": []}
        for ch in e:
            t = tail(ch)
            if t == "loc":
                rec["lon"], rec["lat"] = pts.get(_href(ch), (np.nan, np.nan))
            elif t == "bsn":
                rec["name"] = ch.text
            elif t == "boc":
                rec["operator"] = ch.text
            elif t == "bri":
                for x in ch:
                    if tail(x) == "brn" and x.text:
                        rec["routes"].append(x.text)
                    elif tail(x) == "brt" and x.text:
                        rec["classes"].append(int(x.text))
        rows.append(rec)
    d = pd.DataFrame(rows).dropna(subset=["lon"])
    from shapely import points
    d = d[area.buffer(0.01).contains(points(d["lon"].to_numpy(), d["lat"].to_numpy()))].copy()
    d["demand_only"] = d["classes"].map(lambda c: len(c) > 0 and set(c) <= {4})
    d["classes"] = d["classes"].map(lambda c: ",".join(map(str, sorted(set(c)))))
    d["routes"] = d["routes"].map(lambda r: "|".join(dict.fromkeys(r)))
    d["source"] = "P11"
    return d.reset_index(drop=True)


def bus_stops_gtfs(area) -> pd.DataFrame:
    """GTFS（CC0 のフィード）の停留所。"""
    d = pd.read_csv(_ex("GTFS_RC") / "stops.txt", dtype=str)
    d = d.assign(lon=d["stop_lon"].astype(float), lat=d["stop_lat"].astype(float), name=d["stop_name"],
                 operator="レイディアントシティ横濱（GTFS）", routes="GTFS:レイディアントシティ横濱", classes="",
                 demand_only=False, source="GTFS_RC")
    from shapely import points
    d = d[area.buffer(0.01).contains(points(d["lon"].to_numpy(), d["lat"].to_numpy()))]
    return d[["name", "operator", "routes", "classes", "lon", "lat", "demand_only", "source"]].reset_index(drop=True)


def bus_routes_n07(area):
    """N07-22 のバスルートの線（2022 年度版は系統名を持たず、事業者名だけ）。既存のバスが走る道の判定に使う。"""
    import geopandas as gpd
    from shapely.geometry import LineString
    _, curves, feats, tail = _ksj_xml(next(_ex("N07").rglob("N07-22_14.xml")))
    rows = []
    for e in feats:
        if tail(e) != "BusRoute":
            continue
        rec = {"operator": None, "geom": None}
        for ch in e:
            if tail(ch) == "loc":
                c = curves.get(_href(ch))
                rec["geom"] = LineString(c) if c is not None and len(c) > 1 else None
            elif tail(ch) == "boc":
                rec["operator"] = ch.text
        rows.append(rec)
    d = pd.DataFrame(rows).dropna(subset=["geom"])
    g = gpd.GeoDataFrame(d[["operator"]], geometry=list(d["geom"]), crs=CRS_LL)
    return g[g.intersects(area)].reset_index(drop=True)


def n13_roads(area):
    """N13（電子国土基本図の道路中心線）。幅員区分 width_class（1..6）と種別。"""
    import geopandas as gpd
    parts = []
    for key in ("N13_5339", "N13_5239"):
        f = next(_ex(key).rglob("*.geojson"))
        g = gpd.read_file(f, bbox=tuple(area.buffer(0.01).bounds))
        parts.append(g)
    g = pd.concat(parts, ignore_index=True)
    g = gpd.GeoDataFrame(g, geometry="geometry", crs=parts[0].crs).to_crs(CRS_LL)
    g["width_class"] = pd.to_numeric(g["N13_006"], errors="coerce").fillna(6).astype(int)
    g["road_type"] = pd.to_numeric(g["N13_002"], errors="coerce").fillna(5).astype(int)
    g["category"] = pd.to_numeric(g["N13_003"], errors="coerce").fillna(6).astype(int)
    return g[["width_class", "road_type", "category", "N13_004", "geometry"]]


# ---------------------------------------------------------------- OSM

def osm_graph(kind: str, area):
    """OSM の道の網（kind = "walk" または "drive"）。data/jp/raw/osm_{kind}{_区}.graphml にキャッシュ。"""
    import osmnx as ox
    ox.settings.use_cache = True
    ox.settings.cache_folder = str(RAW / "osm_cache")
    # overpass-api.de が混んでいて断られることがあるので、既定は別の公開サーバー（TSH_OVERPASS_URL で変えられる）
    ox.settings.overpass_url = os.environ.get("TSH_OVERPASS_URL", "https://overpass-api.de/api")
    ox.settings.requests_timeout = 600
    ox.settings.overpass_rate_limit = False
    ox.settings.max_query_area_size = 40_000_000     # 約 40 km² ずつに分けて聞く（混んだサーバーでも通りやすい）
    tag = "_" + "-".join(WARDS) if WARDS else ""
    p = RAW / f"osm_{kind}{tag}.graphml"
    if p.exists():
        return ox.load_graphml(p)
    # 境界から 300 m 外まで取る（市境の近くの人が市外のバス停まで歩く道を切らないため）
    poly = area.buffer(0.003)
    g = ox.graph_from_polygon(poly, network_type=kind, simplify=True, retain_all=False)
    ox.save_graphml(g, p)
    return g


# ---------------------------------------------------------------- 書き出し

def download() -> None:
    import requests
    RAW.mkdir(parents=True, exist_ok=True)
    url = {k: u for k, _, u, _, _ in SOURCES}
    for key, fn in RAW_FILES.items():
        p = RAW / fn
        if not p.exists():
            print("取得:", key)
            r = requests.get(url[key], timeout=300, headers={"User-Agent": "tsh-jp-feeder/0.1"})
            r.raise_for_status()
            p.write_bytes(r.content)
        d = EX / fn.removesuffix(".zip")
        if not d.exists():
            zipfile.ZipFile(p).extractall(d)
    if os.environ.get("ODPT_TOKEN"):
        print("ODPT_TOKEN があるが、v1 では基本ライセンスのデータはまだ使わない（デモに「未使用」と表示）")
    _, area = boundary()
    for kind in ("drive",):
        g = osm_graph(kind, area)
        print(f"OSM {kind}: 節点 {g.number_of_nodes():,}、辺 {g.number_of_edges():,}")


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "download"
    if cmd == "download":
        download()
    else:
        sys.exit(f"不明なコマンド: {cmd}")


# ---------------------------------------------------------------- ODPT のトークン

ODPT_ENV = Path.home() / ".config" / "tsh" / "odpt.env"


def odpt_token(name: str = "ODPT_TOKEN") -> str | None:
    """ODPT のトークン。環境変数を先に見て、なければ ~/.config/tsh/odpt.env（リポジトリの外）から読む。
    値は表示も記録もしない（呼び出し側も、値を含む URL を表示しないこと）。"""
    v = os.environ.get(name, "").strip()
    if v:
        return v
    if ODPT_ENV.exists():
        for line in ODPT_ENV.read_text(encoding="utf-8").splitlines():
            k, sep, val = line.partition("=")
            if sep and k.strip() == name and val.strip():
                return val.strip().strip('"').strip("'")
    return None


# ---------------------------------------------------------------- 既存のバスの本数（ODPT 基本ライセンス）

ODPT_GTFS = {"横浜市": "files/YokohamaMunicipal/data/YokohamaMunicipal-Bus-GTFS.zip"}
FREQ_WINDOW = (7 * 60, 9 * 60)       # 平日の朝 7:00〜8:59
FREQ_MIN = 4                         # 2 時間で 4 本以上（1 時間に 2 本以上 = 30 分に 1 本。練馬区の定義）
ODPT_NOTICE = ("このデモの既存のバスの本数は、公共交通オープンデータセンター（ODPT）が提供する横浜市交通局のデータを"
               "使っています。データの正確性・完全性は保証されていません。データの内容について、交通事業者へ直接"
               "問い合わせないでください。")


def odpt_gtfs(operator: str = "横浜市") -> Path | None:
    """ODPT の基本ライセンスの GTFS（data/jp/raw に保存。トークンは URL ごと表示しない）。"""
    import requests
    p = RAW / f"odpt_{ODPT_GTFS[operator].split('/')[1]}_gtfs.zip"
    if not p.exists():
        tok = odpt_token()
        if not tok:
            return None
        try:
            r = requests.get("https://api.odpt.org/api/v4/" + ODPT_GTFS[operator], params={"acl:consumerKey": tok},
                             timeout=300)
        except requests.RequestException as e:
            # 例外の文にはトークン入りの URL が含まれることがあるので、種類の名前だけを出す
            print(f"ODPT の GTFS（{operator}）が取れなかった: {type(e).__name__}")
            return None
        if r.status_code != 200:
            print(f"ODPT の GTFS（{operator}）が取れなかった: HTTP {r.status_code}")
            return None
        p.write_bytes(r.content)
    return p


def _hhmm(s: pd.Series) -> np.ndarray:
    t = s.str.split(":", expand=True).astype(float)
    return (t[0] * 60 + t[1]).to_numpy()


def stop_frequency(stops: pd.DataFrame) -> tuple[np.ndarray, dict]:
    """P11 の停留所ごとの、平日朝 7〜9 時の発車本数（分かるものだけ。分からなければ NaN）。
    ODPT の GTFS がある事業者（横浜市交通局）だけの停留所は、名前が同じで 80 m 以内の GTFS の停留所（のりば）の
    発車の合計にする。ほかの事業者が入る停留所・GTFS の無い事業者の停留所は NaN（「近い」と数え続ける）。"""
    out = np.full(len(stops), np.nan)
    info = {"operators_with_timetable": [], "n_known": 0, "share_known": 0.0, "gtfs_feed": None}
    for op in ODPT_GTFS:
        p = odpt_gtfs(op)
        if p is None:
            continue
        z = zipfile.ZipFile(p)
        rd = lambda n: pd.read_csv(z.open(n), dtype=str)          # noqa: E731
        cal = rd("calendar.txt")
        wk = set(cal.loc[cal["wednesday"] == "1", "service_id"])
        trips = rd("trips.txt")
        trips = trips[trips["service_id"].isin(wk)]
        st = rd("stop_times.txt")
        st = st[st["trip_id"].isin(set(trips["trip_id"]))]
        t = _hhmm(st["departure_time"].fillna(st["arrival_time"]))
        st = st[(t >= FREQ_WINDOW[0]) & (t < FREQ_WINDOW[1])]
        # 終点（その便の最後の停留所）は発車ではないので外す
        last = rd("stop_times.txt").assign(seq=lambda d: d["stop_sequence"].astype(int)).groupby("trip_id")["seq"].max()
        st = st[st["stop_sequence"].astype(int).to_numpy() < last.reindex(st["trip_id"]).to_numpy()]
        dep = st.groupby("stop_id").size()
        gs = rd("stops.txt")
        gs["dep"] = gs["stop_id"].map(dep).fillna(0)
        fi = rd("feed_info.txt").iloc[0]
        info["gtfs_feed"] = f"{fi['feed_publisher_name']} {fi.get('feed_version', '')}（{fi['feed_start_date']}〜{fi['feed_end_date']}）"
        from pyproj import Transformer
        tr = Transformer.from_crs(CRS_LL, CRS_M, always_xy=True)
        gx, gy = tr.transform(gs["stop_lon"].astype(float).to_numpy(), gs["stop_lat"].astype(float).to_numpy())
        from scipy.spatial import cKDTree
        tree = cKDTree(np.c_[gx, gy])
        mine = (stops["operator"].fillna("") == op).to_numpy()
        sx, sy = tr.transform(stops["lon"].to_numpy(), stops["lat"].to_numpy())
        norm = lambda s: str(s).replace(" ", "").replace("　", "")      # noqa: E731
        gname = gs["stop_name"].map(norm).to_numpy()
        gdep = gs["dep"].to_numpy()
        for i in np.flatnonzero(mine):
            near = tree.query_ball_point([sx[i], sy[i]], r=80.0)
            same = [j for j in near if gname[j] == norm(stops["name"].iloc[i])]
            if same:
                out[i] = float(gdep[same].sum())
        info["operators_with_timetable"].append(op)
    info["n_known"] = int(np.isfinite(out).sum())
    info["share_known"] = round(float(np.isfinite(out).mean()), 4) if len(out) else 0.0
    info["n_low_freq"] = int((out < FREQ_MIN).sum())
    info["rule"] = f"平日 7:00〜8:59 の発車が {FREQ_MIN} 本以上（1 時間に 2 本以上）の停留所だけを「近い」と数える"
    return out, info
