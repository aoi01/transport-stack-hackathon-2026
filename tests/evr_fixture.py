"""evr_* の試験に使う、作りものの小さな町（GTFS の zip、OSM の道路、標高タイル）。実在のデータではない。

町の形（m。原点は駅 A）:
  系統 1: A(0,0) ─ 東へ 4 km ─ B(4000,0)。途中 x=2000〜2400 は幅員区分 3.0〜5.5 m、x=3000〜3200 は橋（下は深さ 15 m の谷）
  系統 2: B(4000,0) ─ 北へ 3 km ─ C(4000,3000)。y=1000〜1300 に高さ制限 3.2 m、y=2000〜2600 は自動車専用道（80 km/h）
  系統 3: A(0,0) ─ 北へ 2.5 km ─ E(0,2500)。一方通行・幅 4 m。朝夕だけ走る
  営業所 D(500,−800)。標高は 10 + 0.02 × y（北へ 2% の上り）、橋の下だけ −15 m。
  x=1000 を南北に横切る道に高さ制限 3.0 m（系統 1 は横切るだけなので拾ってはいけない）
"""
from __future__ import annotations

import gzip
import io
import json
import zipfile
from pathlib import Path

import numpy as np

from tsh.evr_dem import tile_xy
from tsh.evr_geo import Proj

LON0, LAT0 = 139.60, 35.45
PROJ = Proj(LON0, LAT0)
DEPOT = (500.0, -800.0)


def ll(x: float, y: float) -> tuple[float, float]:
    lon, lat = PROJ.ll(x, y)
    return float(lon), float(lat)


def ground(x: np.ndarray, y: np.ndarray) -> np.ndarray:
    z = 10.0 + 0.02 * np.asarray(y, float)
    valley = (np.asarray(x) > 3000) & (np.asarray(x) < 3200) & (np.abs(np.asarray(y)) < 60)
    return np.where(valley, z - 15.0, z)


def _csv(header: list[str], rows: list[list]) -> str:
    return "\n".join([",".join(header)] + [",".join(str(v) for v in r) for r in rows]) + "\n"


def _hms(m: float) -> str:
    s = int(round(m * 60))
    return f"{s // 3600:02d}:{s % 3600 // 60:02d}:{s % 60:02d}"


LINES = {
    "1": [(x, 0.0) for x in range(0, 4001, 100)],
    "2": [(4000.0, y) for y in range(0, 3001, 100)],
    "3": [(0.0, y) for y in range(0, 2501, 100)],
}
RUN = {"1": 16.0, "2": 12.0, "3": 10.0}


def make_gtfs(path: Path, with_shapes: bool = True, block_ids: bool = False) -> Path:
    stops, stop_times, trips, shapes = [], [], [], []
    stop_ids: dict[tuple[str, int], list[str]] = {}
    for r, pts in LINES.items():
        for d in (0, 1):
            base = pts[::4] if pts[::4][-1] == pts[-1] else pts[::4] + [pts[-1]]     # 400 m おき。終点は必ず入れる
            seq = base if d == 0 else base[::-1]
            ids = []
            for k, (x, y) in enumerate(seq):
                sid = f"S{r}_{d}_{k}"
                # 上りと下りの停留所は道の両側に 8 m ずらす
                off = 8.0 if d == 0 else -8.0
                ox, oy = (0.0, -off) if r == "1" else (off, 0.0)
                lon, lat = ll(x + ox, y + oy)
                name = {(0.0, 0.0): "駅前", (4000.0, 0.0): "東団地", (4000.0, 3000.0): "北高校", (0.0, 2500.0): "丘の上"}.get(
                    (float(x), float(y)), f"{r}系統{k}丁目")
                stops.append([sid, name, round(lat, 7), round(lon, 7)])
                ids.append(sid)
            stop_ids[(r, d)] = ids
            line = pts if d == 0 else pts[::-1]
            for k, (x, y) in enumerate(line):
                lon, lat = ll(x, y)
                shapes.append([f"SH{r}_{d}", round(lat, 7), round(lon, 7), k + 1])

    def add_trips(r: str, service: str, times: list[float]) -> None:
        for d in (0, 1):
            for t0 in times:
                tid = f"T{r}_{d}_{service}_{int(t0)}"
                trips.append([f"R{r}", service, tid, f"SH{r}_{d}" if with_shapes else "", d,
                              "東団地" if (r, d) == ("1", 0) else "駅前", f"B{r}" if block_ids else ""])
                ids = stop_ids[(r, d)]
                for k, sid in enumerate(ids):
                    t = t0 + (d * 5) + RUN[r] * k / (len(ids) - 1)
                    stop_times.append([tid, _hms(t), _hms(t), sid, k + 1])

    add_trips("1", "WK", [360 + 10 * i for i in range(97)])          # 6:00〜22:00、10 分おき
    add_trips("2", "WK", [360 + 20 * i for i in range(49)])          # 20 分おき
    add_trips("3", "WK", [420 + 15 * i for i in range(8)] + [1020 + 15 * i for i in range(8)])   # 7〜9 時、17〜19 時
    add_trips("1", "SAT", [420 + 15 * i for i in range(60)])
    add_trips("1", "SUN", [480 + 20 * i for i in range(40)] + [1500.0])    # 25:00 発の深夜便つき
    files = {
        "agency.txt": _csv(["agency_id", "agency_name", "agency_url", "agency_timezone"],
                           [["A1", "試験市交通局", "https://example.invalid", "Asia/Tokyo"]]),
        "feed_info.txt": _csv(["feed_publisher_name", "feed_publisher_url", "feed_lang", "feed_start_date", "feed_end_date",
                               "feed_version"], [["試験市交通局", "https://example.invalid", "ja", "20261101", "20271031", "t1"]]),
        "routes.txt": _csv(["route_id", "agency_id", "route_short_name", "route_long_name", "route_type"],
                           [[f"R{r}", "A1", r, f"{r}系統", 3] for r in LINES]),
        "calendar.txt": _csv(["service_id", "monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday",
                              "start_date", "end_date"],
                             [["WK", 1, 1, 1, 1, 1, 0, 0, "20261101", "20271031"],
                              ["SAT", 0, 0, 0, 0, 0, 1, 0, "20261101", "20271031"],
                              ["SUN", 0, 0, 0, 0, 0, 0, 1, "20261101", "20271031"]]),
        # 11/3（火・祝）と 11/23（月・祝）は平日ダイヤを取り消して休日ダイヤ
        "calendar_dates.txt": _csv(["service_id", "date", "exception_type"],
                                   [["WK", "20261103", 2], ["SUN", "20261103", 1], ["WK", "20261123", 2], ["SUN", "20261123", 1]]),
        "stops.txt": _csv(["stop_id", "stop_name", "stop_lat", "stop_lon"], stops),
        "trips.txt": _csv(["route_id", "service_id", "trip_id", "shape_id", "direction_id", "trip_headsign", "block_id"], trips),
        "stop_times.txt": _csv(["trip_id", "arrival_time", "departure_time", "stop_id", "stop_sequence"], stop_times),
    }
    if with_shapes:
        files["shapes.txt"] = _csv(["shape_id", "shape_pt_lat", "shape_pt_lon", "shape_pt_sequence"], shapes)
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        for name, text in files.items():
            z.writestr(name, text)
    return path


def _way(wid: int, pts: list[tuple[float, float]], tags: dict) -> dict:
    return {"id": wid, "t": tags, "g": [[round(v, 7) for v in ll(x, y)] for x, y in pts]}


def osm_ways() -> list[dict]:
    w = [
        _way(1, [(-200, 0), (0, 0), (1000, 0), (2000, 0)], {"highway": "primary", "lanes": "2", "name": "駅前通り"}),
        _way(2, [(2000, 0), (2400, 0)], {"highway": "primary", "yh:WIDTH": "3.0m〜5.5m", "name": "駅前通り"}),
        _way(3, [(2400, 0), (3000, 0)], {"highway": "primary", "lanes": "2", "name": "駅前通り"}),
        _way(4, [(3000, 0), (3200, 0)], {"highway": "primary", "lanes": "2", "bridge": "yes", "name": "谷の橋"}),
        _way(5, [(3200, 0), (4000, 0), (4200, 0)], {"highway": "primary", "lanes": "2", "name": "駅前通り"}),
        _way(6, [(1000, -500), (1000, 0), (1000, 500)], {"highway": "tertiary", "maxheight": "3.0", "name": "ガード下の道"}),
        _way(7, [(4000, 0), (4000, 1000)], {"highway": "tertiary", "width": "5.0", "name": "団地通り"}),
        _way(8, [(4000, 1000), (4000, 1300)], {"highway": "tertiary", "width": "5.0", "maxheight": "3.2 m", "name": "線路下"}),
        _way(9, [(4000, 1300), (4000, 2000)], {"highway": "tertiary", "width": "5.0", "name": "団地通り"}),
        _way(10, [(4000, 2000), (4000, 2600)], {"highway": "trunk", "motorroad": "yes", "maxspeed": "80", "lanes": "2", "name": "北バイパス"}),
        _way(11, [(4000, 2600), (4000, 3000), (4000, 3200)], {"highway": "tertiary", "width": "7", "name": "高校通り"}),
        _way(12, [(0, 0), (0, 2500), (0, 2700)], {"highway": "residential", "oneway": "yes", "width": "4", "name": "丘の道"}),
        _way(13, [(0, 0), (500, -800)], {"highway": "service", "name": "車庫の道"}),
        _way(14, [(0, 2500), (4000, 3000)], {"highway": "secondary", "lanes": "2", "name": "尾根道"}),
    ]
    return w        # 交わる道は、実際の OSM と同じく交点の点を共有する


def make_osm(cache: Path) -> None:
    d = cache / "osm"
    d.mkdir(parents=True, exist_ok=True)
    with gzip.open(d / "roads_0.000_0.000.json.gz", "wt", encoding="utf-8") as f:
        json.dump(osm_ways(), f, ensure_ascii=False)
    lon, lat = ll(100, 100)
    pois = [{"type": "node", "id": 1, "lat": lat, "lon": lon, "tags": {"amenity": "charging_station", "name": "駅前充電所"}},
            {"type": "way", "id": 2, "center": {"lat": ll(2000, 1500)[1], "lon": ll(2000, 1500)[0]},
             "tags": {"power": "substation", "name": "試験変電所", "voltage": "66000"}},
            {"type": "node", "id": 3, "lat": ll(0, 0)[1], "lon": ll(0, 0)[0], "tags": {"amenity": "bus_station", "name": "駅前バスターミナル"}}]
    with gzip.open(d / "pois.json.gz", "wt", encoding="utf-8") as f:
        json.dump(pois, f, ensure_ascii=False)
    (d / "meta.json").write_text(json.dumps({"bbox": [0, 0, 0, 0], "fetched": "2026-12-19", "tiles": 1, "step": 0.05}))


def encode_dem(h: np.ndarray) -> np.ndarray:
    """標高（m）→ 地理院の標高タイルの画素（R, G, B）。"""
    x = np.round(np.asarray(h, float) * 100).astype(np.int64)
    x = np.where(x < 0, x + 2 ** 24, x)
    return np.stack([(x >> 16) & 255, (x >> 8) & 255, x & 255], axis=-1).astype(np.uint8)


def make_dem(cache: Path, z: int = 15) -> int:
    from PIL import Image
    d = cache / "dem" / "dem5a_png"
    d.mkdir(parents=True, exist_ok=True)
    (lon_a, lat_a), (lon_b, lat_b) = ll(-600, -1200), ll(4600, 3600)
    tx, ty = tile_xy(np.array([lon_a, lon_b]), np.array([lat_a, lat_b]), z)
    n = 0
    for ix in range(int(np.floor(tx.min())), int(np.floor(tx.max())) + 1):
        for iy in range(int(np.floor(ty.min())), int(np.floor(ty.max())) + 1):
            px = (ix + (np.arange(256) + 0.5) / 256) / 2 ** z * 360.0 - 180.0
            yy = (iy + (np.arange(256) + 0.5) / 256) / 2 ** z
            lat = np.degrees(np.arctan(np.sinh(np.pi * (1 - 2 * yy))))
            X, Y = PROJ.xy(np.tile(px, (256, 1)), np.tile(lat[:, None], (1, 256)))
            buf = io.BytesIO()
            Image.fromarray(encode_dem(ground(X, Y)), "RGB").save(buf, "PNG")
            (d / f"{z}_{ix}_{iy}.png").write_bytes(buf.getvalue())
            n += 1
    return n


def make_city(root: Path, **gtfs_kw) -> dict:
    """作りものの町一式を root の下に作り、evr_build の設定を返す。"""
    root.mkdir(parents=True, exist_ok=True)
    make_gtfs(root / "gtfs.zip", **gtfs_kw)
    make_osm(root / "cache")
    make_dem(root / "cache")
    lon, lat = ll(*DEPOT)
    return {"key": "sample", "city": "試験市（作りもの）", "operator": "試験市交通局（作りもの）",
            "gtfs": str(root / "gtfs.zip"), "cache": str(root / "cache"),
            "depots": [{"name": "駅南営業所", "lat": lat, "lon": lon}],
            "sources": [], "notice": "実在のデータではありません。"}
