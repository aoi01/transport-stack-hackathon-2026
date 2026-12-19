"""既存バス路線の EV 化シミュレータ: OpenStreetMap の道路（幅・高さ制限・重さ制限・自動車専用道）と施設を読む。

取得は Overpass API（問い合わせ言語 Overpass QL: https://wiki.openstreetmap.org/wiki/Overpass_API/Overpass_QL ）。
タグの意味は OSM Wiki に従う:
  width      車道の幅（m）               https://wiki.openstreetmap.org/wiki/Key:width
  yh:WIDTH   Yahoo! JAPAN / ALPS 由来の幅員区分  https://wiki.openstreetmap.org/wiki/JA:Yahoo/ALPSデータ
  lanes      車線の数                    https://wiki.openstreetmap.org/wiki/Key:lanes
  oneway     一方通行                    https://wiki.openstreetmap.org/wiki/Key:oneway
  maxheight  通れる車の高さの上限（m）    https://wiki.openstreetmap.org/wiki/Key:maxheight
  maxweight  通れる車の重さの上限（t）    https://wiki.openstreetmap.org/wiki/Key:maxweight
  motorroad  自動車専用道路              https://wiki.openstreetmap.org/wiki/Key:motorroad

OSM のデータは ODbL 1.0（© OpenStreetMap contributors）。ここで作る表は派生データベースなので同じ条件に従う。

  python -m tsh.evr_osm fetch <保存先> <南> <西> <北> <東>     … 道路をタイルに分けて取り、gz で保存（やり直し可）
"""
from __future__ import annotations

import gzip
import json
import math
import os
import re
import sys
import time
from pathlib import Path

import numpy as np

from .evr_geo import Proj

HIGHWAYS = ("motorway", "motorway_link", "trunk", "trunk_link", "primary", "primary_link", "secondary",
            "secondary_link", "tertiary", "tertiary_link", "unclassified", "residential", "living_street",
            "service", "busway", "road")
HW_CLASS = {h: i for i, h in enumerate(HIGHWAYS)}
KEEP_TAGS = ("highway", "name", "ref", "width", "yh:WIDTH", "lanes", "oneway", "maxheight", "maxheight:physical",
             "maxweight", "maxspeed", "motorroad", "bridge", "tunnel", "layer", "junction", "access", "bus", "psv",
             "service", "covered")
ENDPOINTS = ("https://overpass-api.de/api/interpreter",
             "https://maps.mail.ru/osm/tools/overpass/api/interpreter",
             "https://overpass.private.coffee/api/interpreter")
UA = {"User-Agent": "evr-sim/0.1 (bus route EV replacement study)"}


# ---------------------------------------------------------------- タグの読み方

_NUM = re.compile(r"\d+(?:[.,]\d+)?")


def parse_meters(v: str | None) -> float | None:
    """"3.3"、"3.3 m"、"3.3m"、"3,3" → 3.3。数字が無い（"default"、"none" など）、フィート表記は None。"""
    if not v:
        return None
    v = v.strip().lower()
    if "'" in v or "ft" in v:
        return None
    m = _NUM.search(v)
    if not m:
        return None
    x = float(m.group(0).replace(",", "."))
    if "cm" in v:
        x /= 100.0
    return x if 0 < x < 100 else None


def parse_tonnes(v: str | None) -> float | None:
    """"14"、"14 t"、"14t" → 14.0。ポンド表記や数字なしは None。"""
    if not v:
        return None
    v = v.strip().lower()
    if "lb" in v or "st" in v:
        return None
    m = _NUM.search(v)
    if not m:
        return None
    x = float(m.group(0).replace(",", "."))
    if "kg" in v:
        x /= 1000.0
    return x if 0 < x < 200 else None


def parse_yh_width(v: str | None) -> tuple[float, float] | None:
    """yh:WIDTH（例 "3.0m〜5.5m"、"13.0m〜"、"1.5m未満"）→ (下限, 上限)。上限なしは inf。"""
    if not v:
        return None
    nums = [float(x.replace(",", ".")) for x in _NUM.findall(v)]
    if len(nums) >= 2:
        return min(nums[:2]), max(nums[:2])
    if len(nums) == 1:
        if "未満" in v or "以下" in v or v.strip().startswith(("〜", "~", "-")):
            return 0.0, nums[0]
        return nums[0], math.inf
    return None


LANE_MIN, LANE_MAX = 2.75, 3.5      # 車線の数しか分からないときの 1 車線の幅の見込み（m）。道路構造令の車線幅 2.75〜3.5 m


def way_width(tags: dict) -> tuple[float, float, str]:
    """道の幅の見込み (下限, 上限, 出どころ)。出どころは "width"（実測のタグ）、"yh"（幅員区分）、
    "lanes"（車線の数 × 2.75〜3.5 m）、""（分からない。下限・上限は NaN）。"""
    w = parse_meters(tags.get("width"))
    if w is not None:
        return w, w, "width"
    yh = parse_yh_width(tags.get("yh:WIDTH"))
    if yh is not None:
        return yh[0], yh[1], "yh"
    try:
        n = int(float(tags.get("lanes", "")))
    except ValueError:
        n = 0
    if n >= 1:
        return n * LANE_MIN, n * LANE_MAX, "lanes"
    return math.nan, math.nan, ""


def is_oneway(tags: dict) -> bool:
    return (tags.get("oneway") in ("yes", "1", "true", "-1") or tags.get("highway") in ("motorway", "motorway_link")
            or tags.get("junction") == "roundabout")


def is_motorroad(tags: dict) -> bool:
    """高速道路・自動車専用道路（highway=motorway 系、または motorroad=yes）。"""
    return tags.get("highway") in ("motorway", "motorway_link") or tags.get("motorroad") == "yes"


# ---------------------------------------------------------------- Overpass

def overpass(query: str, timeout: int = 300, tries: int = 4) -> dict:
    """Overpass に問い合わせる。混んでいるとき（429・504）は待ってから別のサーバーも試す。"""
    import requests
    urls = [u for u in os.environ.get("EVR_OVERPASS_URL", "").split(",") if u] or list(ENDPOINTS)
    last = ""
    for k in range(tries):
        for u in urls:
            try:
                r = requests.post(u, data={"data": query}, headers=UA, timeout=timeout)
                if r.status_code == 200 and r.headers.get("content-type", "").startswith("application/json"):
                    data = r.json()
                    # 時間切れ・メモリ不足のときも HTTP 200 で、remark に「runtime error」と書いて途中までを返してくる
                    if "error" not in str(data.get("remark", "")).lower():
                        return data
                    last = f"{u}: {str(data.get('remark'))[:80]}"
                else:
                    last = f"{u}: HTTP {r.status_code}"
            except requests.RequestException as e:
                last = f"{u}: {type(e).__name__}"
        time.sleep(10 * (k + 1))
    raise RuntimeError(f"Overpass から取れなかった（{last}）")


def tile_boxes(s: float, w: float, n: float, e: float, step: float = 0.05) -> list[tuple[float, float, float, float]]:
    """範囲を step 度のタイルに分ける。"""
    out = []
    ny, nx = max(1, math.ceil((n - s) / step - 1e-9)), max(1, math.ceil((e - w) / step - 1e-9))
    for i in range(ny):
        for j in range(nx):
            out.append((round(s + i * step, 6), round(w + j * step, 6),
                        round(min(n, s + (i + 1) * step), 6), round(min(e, w + (j + 1) * step), 6)))
    return out


def road_query(box: tuple[float, float, float, float]) -> str:
    s, w, n, e = box
    hw = "|".join(HIGHWAYS)
    return f'[out:json][timeout:240];way["highway"~"^({hw})$"]({s},{w},{n},{e});out tags geom;'


def poi_query(box: tuple[float, float, float, float]) -> str:
    s, w, n, e = box
    b = f"({s},{w},{n},{e})"
    return ('[out:json][timeout:240];('
            f'nwr["amenity"="bus_station"]{b};nwr["amenity"="charging_station"]{b};'
            f'nwr["power"="substation"]{b};nwr["landuse"="depot"]{b};'
            f'nwr["name"~"営業所|車庫"]["name"~"バス|交通"]{b};'
            ');out tags center;')


def slim(el: dict) -> dict:
    """way の要素を、使うタグと座標だけにする。"""
    t = el.get("tags", {})
    return {"id": el["id"], "t": {k: t[k] for k in KEEP_TAGS if k in t},
            "g": [[round(p["lon"], 7), round(p["lat"], 7)] for p in el.get("geometry", [])]}


def fetch(out_dir: str | Path, s: float, w: float, n: float, e: float, step: float = 0.05) -> dict:
    """範囲の道路と施設を取って out_dir に保存する（roads_南_西.json.gz、pois.json.gz）。あるタイルは飛ばす。"""
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    boxes = tile_boxes(s, w, n, e, step)
    got = 0
    for k, box in enumerate(boxes):
        p = out / f"roads_{box[0]:.3f}_{box[1]:.3f}.json.gz"
        if p.exists():
            continue
        data = overpass(road_query(box))
        ways = [slim(el) for el in data.get("elements", []) if el.get("type") == "way" and len(el.get("geometry", [])) >= 2]
        with gzip.open(p, "wt", encoding="utf-8") as f:
            json.dump(ways, f, ensure_ascii=False, separators=(",", ":"))
        got += 1
        print(f"道路 {k + 1}/{len(boxes)}: {len(ways):,} 本", flush=True)
        time.sleep(2)
    p = out / "pois.json.gz"
    if not p.exists():
        data = overpass(poi_query((s, w, n, e)))
        with gzip.open(p, "wt", encoding="utf-8") as f:
            json.dump(data.get("elements", []), f, ensure_ascii=False, separators=(",", ":"))
    meta = {"bbox": [s, w, n, e], "step": step, "tiles": len(boxes), "fetched": time.strftime("%Y-%m-%d")}
    mp = out / "meta.json"
    if got or not mp.exists():
        mp.write_text(json.dumps(meta), encoding="utf-8")
    return meta


def load_ways(out_dir: str | Path) -> list[dict]:
    """保存したタイルを読み、way を 1 つずつ（タイルの境で重なったものは id で 1 つに）。"""
    seen: set[int] = set()
    ways = []
    for p in sorted(Path(out_dir).glob("roads_*.json.gz")):
        with gzip.open(p, "rt", encoding="utf-8") as f:
            for wy in json.load(f):
                if wy["id"] not in seen and wy["t"].get("highway") in HW_CLASS and len(wy["g"]) >= 2:
                    seen.add(wy["id"])
                    ways.append(wy)
    return ways


def load_pois(out_dir: str | Path) -> list[dict]:
    p = Path(out_dir) / "pois.json.gz"
    if not p.exists():
        return []
    with gzip.open(p, "rt", encoding="utf-8") as f:
        els = json.load(f)
    out = []
    for el in els:
        c = el.get("center") or el
        if "lat" not in c:
            continue
        out.append({"id": f'{el["type"][0]}{el["id"]}', "lon": c["lon"], "lat": c["lat"], "t": el.get("tags", {})})
    return out


# ---------------------------------------------------------------- 計算に使う形

class Roads:
    """道路の属性（way ごと）と、照合に使う短い線分（20 m 以下に刻んだもの）。"""

    def __init__(self, ways: list[dict], proj: Proj, piece: float = 20.0):
        n = len(ways)
        self.proj = proj
        self.osm_id = np.array([w["id"] for w in ways], np.int64)
        self.hw = np.array([HW_CLASS[w["t"]["highway"]] for w in ways], np.int16)
        self.name = [w["t"].get("name", "") for w in ways]
        self.w_lo = np.full(n, np.nan)
        self.w_hi = np.full(n, np.nan)
        self.w_src = np.empty(n, object)
        self.oneway = np.zeros(n, bool)
        self.motor = np.zeros(n, bool)
        self.maxspeed = np.full(n, np.nan)
        self.maxheight = np.full(n, np.nan)
        self.maxweight = np.full(n, np.nan)
        self.bridge = np.zeros(n, bool)
        self.tunnel = np.zeros(n, bool)
        seg = []
        self.way_xy: list[tuple[np.ndarray, np.ndarray]] = []
        for i, w in enumerate(ways):
            t = w["t"]
            self.w_lo[i], self.w_hi[i], self.w_src[i] = way_width(t)
            self.oneway[i] = is_oneway(t)
            self.motor[i] = is_motorroad(t)
            ms = parse_meters(t.get("maxspeed"))       # 数字だけ読む（km/h）
            self.maxspeed[i] = ms if ms is not None else np.nan
            mh = parse_meters(t.get("maxheight")) or parse_meters(t.get("maxheight:physical"))
            self.maxheight[i] = mh if mh is not None else np.nan
            mw = parse_tonnes(t.get("maxweight"))
            self.maxweight[i] = mw if mw is not None else np.nan
            self.bridge[i] = t.get("bridge", "no") not in ("no", "")
            self.tunnel[i] = t.get("tunnel", "no") not in ("no", "") or t.get("covered") == "yes"
            g = np.asarray(w["g"], float)
            x, y = proj.xy(g[:, 0], g[:, 1])
            self.way_xy.append((x, y))
            for a in range(len(x) - 1):
                L = math.hypot(x[a + 1] - x[a], y[a + 1] - y[a])
                k = max(1, int(math.ceil(L / piece)))
                for j in range(k):
                    t0, t1 = j / k, (j + 1) / k
                    seg.append((x[a] + (x[a + 1] - x[a]) * t0, y[a] + (y[a + 1] - y[a]) * t0,
                                x[a] + (x[a + 1] - x[a]) * t1, y[a] + (y[a + 1] - y[a]) * t1, i))
        s = np.array(seg, float).reshape(-1, 5)
        self.sx1, self.sy1, self.sx2, self.sy2 = s[:, 0], s[:, 1], s[:, 2], s[:, 3]
        self.seg_way = s[:, 4].astype(np.int64)
        self.seg_bearing = np.degrees(np.arctan2(self.sy2 - self.sy1, self.sx2 - self.sx1)) % 180.0
        self._tree = None

    def tree(self):
        if self._tree is None:
            from scipy.spatial import cKDTree
            self._tree = cKDTree(np.c_[(self.sx1 + self.sx2) / 2, (self.sy1 + self.sy2) / 2])
        return self._tree

    def __len__(self) -> int:
        return len(self.osm_id)


class Graph:
    """道路の網（頂点 = 座標が同じ点、辺 = 隣り合う点。一方通行は向きを守る）。回送の道のりを測るのに使う。"""

    def __init__(self, ways: list[dict], proj: Proj, skip_private: bool = True):
        from scipy.sparse import csr_matrix
        key: dict[tuple[float, float], int] = {}
        xs: list[float] = []
        ys: list[float] = []
        src: list[int] = []
        dst: list[int] = []
        wt: list[float] = []
        for w in ways:
            t = w["t"]
            if skip_private and t.get("access") in ("private", "no") and t.get("bus") not in ("yes", "designated") \
                    and t.get("psv") not in ("yes", "designated"):
                continue
            g = np.asarray(w["g"], float)
            x, y = proj.xy(g[:, 0], g[:, 1])
            ids = []
            for lon, lat, px, py in zip(g[:, 0], g[:, 1], x, y):
                k = (lon, lat)
                if k not in key:
                    key[k] = len(xs)
                    xs.append(float(px))
                    ys.append(float(py))
                ids.append(key[k])
            one = is_oneway(t)
            rev = t.get("oneway") == "-1"
            for a in range(len(ids) - 1):
                L = math.hypot(x[a + 1] - x[a], y[a + 1] - y[a])
                if ids[a] == ids[a + 1]:
                    continue
                if not (one and rev):
                    src.append(ids[a]); dst.append(ids[a + 1]); wt.append(L)
                if not one or rev:
                    src.append(ids[a + 1]); dst.append(ids[a]); wt.append(L)
        n = len(xs)
        self.x, self.y = np.array(xs), np.array(ys)
        self.m = csr_matrix((wt, (src, dst)), shape=(n, n)) if n else None
        self._tree = None

    def snap(self, x, y) -> tuple[np.ndarray, np.ndarray]:
        """点にいちばん近い頂点（番号, 距離 m）。"""
        if self._tree is None:
            from scipy.spatial import cKDTree
            self._tree = cKDTree(np.c_[self.x, self.y])
        d, i = self._tree.query(np.c_[np.asarray(x, float), np.asarray(y, float)])
        return i, d

    def distances(self, from_xy: tuple[np.ndarray, np.ndarray], to_xy: tuple[np.ndarray, np.ndarray],
                  limit: float = 60_000.0, chunk: int = 16) -> np.ndarray:
        """from の各点から to の各点への道のり（m）の表。届かないところは inf。点から頂点までの直線の距離を足す。
        出発点を chunk 個ずつに分けて Dijkstra 法で解く（全頂点への距離の表は大きいので、要る列だけ残す）。"""
        from scipy.sparse.csgraph import dijkstra
        fi, fd = self.snap(*from_xy)
        ti, td = self.snap(*to_xy)
        uniq, inv = np.unique(fi, return_inverse=True)
        rows = np.empty((len(uniq), len(ti)))
        for a in range(0, len(uniq), chunk):
            dm = dijkstra(self.m, directed=True, indices=uniq[a:a + chunk], limit=limit)
            rows[a:a + chunk] = dm[:, ti]
        return rows[inv] + fd[:, None] + td[None, :]


if __name__ == "__main__":
    if len(sys.argv) >= 7 and sys.argv[1] == "fetch":
        print(fetch(sys.argv[2], *(float(v) for v in sys.argv[3:7])))
    else:
        sys.exit(__doc__)
