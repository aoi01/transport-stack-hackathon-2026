"""既存バス路線の EV 化シミュレータ: バスの経路の線を OSM の道に重ね、道幅・高さ制限・重さ制限・自動車専用道を拾う。

やり方: 経路の線を 15 m ごとの点に取り直し、点ごとに「25 m 以内で、向きの差が 35 度以内の、いちばん近い道の線分」を選ぶ。
交差点で横切る道を拾わないよう、向きの合うものだけを見る。

道幅の判定は車両制限令（昭和 36 年政令第 265 号）第 5 条（市街地区域内の道路）に合わせる:
  https://laws.e-gov.go.jp/law/336CO0000000265
  - 一方通行でない道: 車両の幅 ≦（車道の幅 − 0.5 m）÷ 2  → 必要な車道の幅 = 2 × 車両の幅 + 0.5 m
  - 一方通行の道:     車両の幅 ≦  車道の幅 − 0.5 m       → 必要な車道の幅 = 車両の幅 + 0.5 m
OSM の幅は、実測の width タグがあるのは一部で、多くは幅員区分（yh:WIDTH）か車線数からの見込み。
だから結果は「下限でも足りる（可）」「上限なら足りるが下限では足りない（要確認）」「上限でも足りない（不可）」の 3 つで出す。
今そこをバスが走っている以上、不可・要確認は「今は中型・小型の車で走っている区間かもしれない」という印として使う。
"""
from __future__ import annotations

import math

import numpy as np

from .evr_geo import angle_diff_undirected, bearing_deg, resample
from .evr_osm import Roads

STEP = 15.0            # 経路を取り直す間隔（m）
RADIUS = 25.0          # 道を探す半径（m）
MAX_ANGLE = 35.0       # 向きの差の上限（度）
MAX_VEHICLE_WIDTH = 2.5  # 車両制限令 第 3 条の車両の幅の上限（m）
MIN_RUN = 2            # 高さ・重さの制限は、同じ道に続けてこの数の点が乗ったときだけ拾う（横切る道の誤検出よけ）


def required_width(vehicle_width: float, oneway: bool) -> float:
    """車両制限令 第 5 条の、その車が通れる車道の幅の下限（m）。"""
    return vehicle_width + 0.5 if oneway else 2 * vehicle_width + 0.5


def width_status(w_lo: float, w_hi: float, vehicle_width: float, oneway: bool) -> str:
    """"ok"（下限でも足りる）、"check"（上限なら足りる）、"ng"（上限でも足りない）、"unknown"（幅が分からない）。"""
    if math.isnan(w_lo) or math.isnan(w_hi):
        return "unknown"
    need = required_width(vehicle_width, oneway)
    if w_lo >= need:
        return "ok"
    if w_hi >= need:
        return "check"
    return "ng"


def match_line(x: np.ndarray, y: np.ndarray, roads: Roads, step: float = STEP, radius: float = RADIUS,
               max_angle: float = MAX_ANGLE) -> dict:
    """経路の線を道に重ねる。返り値: {"x", "y", "s"（始点からの m）, "way"（道の番号、無ければ −1）, "dist"（m）}。"""
    px, py, s = resample(np.asarray(x, float), np.asarray(y, float), step)
    n = len(px)
    way = np.full(n, -1, np.int64)
    dist = np.full(n, np.nan)
    if len(roads) == 0 or n == 0:
        return {"x": px, "y": py, "s": s, "way": way, "dist": dist}
    brg = bearing_deg(px, py)
    k = 12
    d0, idx = roads.tree().query(np.c_[px, py], k=k, distance_upper_bound=radius + 12.0)
    idx = np.where(np.isfinite(d0), idx, 0)
    ok = np.isfinite(d0)
    x1, y1, x2, y2 = roads.sx1[idx], roads.sy1[idx], roads.sx2[idx], roads.sy2[idx]
    dx, dy = x2 - x1, y2 - y1
    L2 = np.maximum(dx * dx + dy * dy, 1e-9)
    t = np.clip(((px[:, None] - x1) * dx + (py[:, None] - y1) * dy) / L2, 0, 1)
    dd = np.hypot(px[:, None] - (x1 + t * dx), py[:, None] - (y1 + t * dy))
    ang = angle_diff_undirected(brg[:, None], roads.seg_bearing[idx])
    good = ok & (dd <= radius) & (ang <= max_angle)
    score = np.where(good, dd + ang * 0.15, np.inf)        # 近さを主に、向きの合い方を少し足す
    j = np.argmin(score, axis=1)
    rows = np.arange(n)
    hit = np.isfinite(score[rows, j])
    way[hit] = roads.seg_way[idx[rows, j]][hit]
    dist[hit] = dd[rows, j][hit]
    return {"x": px, "y": py, "s": s, "way": way, "dist": dist}


def _runs(key: np.ndarray) -> list[tuple[int, int]]:
    """同じ値が続く区間の (始まり, 終わりの次) の列。"""
    if len(key) == 0:
        return []
    cut = np.flatnonzero(np.r_[True, key[1:] != key[:-1], True])
    return [(int(a), int(b)) for a, b in zip(cut[:-1], cut[1:])]


def checks(m: dict, roads: Roads, step: float = STEP) -> dict:
    """重ねた結果から、経路ごとの道の条件をまとめる。

    返り値:
      matched     道に重なった点の割合
      narrow      幅 2.5 m の車には狭いかもしれない区間の列。各要素 [始点からの km, 長さ m, 幅の下限, 幅の上限（無限は 99）,
                  一方通行か 0/1, 出どころ（w=実測, y=幅員区分, l=車線数）, 中ほどの緯度, 経度]
      unknown_km  幅が分からない道を走る長さ（km）
      height      高さ制限の地点 [[上限 m, 緯度, 経度, 道の名前]]（4.1 m 未満だけ。同じ道は 1 回）
      weight      重さ制限の地点 [[上限 t, 緯度, 経度, 道の名前]]（25 t 未満だけ）
      motor_km    高速道路・自動車専用道路を走る長さ（km）、motor_over60_km はそのうち最高速度が 60 km/h を超えるか不明の長さ
      structure   橋・トンネルに乗っている点（標高の補正に使う。bool の列）
    """
    way = m["way"]
    n = len(way)
    hit = way >= 0
    w = np.where(hit, way, 0)
    lo = np.where(hit, roads.w_lo[w], np.nan)
    hi = np.where(hit, roads.w_hi[w], np.nan)
    one = np.where(hit, roads.oneway[w], False)
    proj = roads.proj
    out: dict = {"matched": float(hit.mean()) if n else 0.0}

    # 道幅: 幅 2.5 m の車（車両制限令 第 3 条の幅の上限）が通れないかもしれない続きを区間にする。
    # 対面通行は幅の下限が 5.5 m 未満、一方通行は 3.0 m 未満。これより広い道は、どの大きさのバスでも幅は足りる。
    src_code = {"width": "w", "yh": "y", "lanes": "l", "": ""}
    need = np.where(one, required_width(MAX_VEHICLE_WIDTH, True), required_width(MAX_VEHICLE_WIDTH, False))
    narrow_key = np.where(hit & np.isfinite(lo) & (lo < need), way, -1)
    narrow = []
    for a, b in _runs(narrow_key):
        if narrow_key[a] < 0:
            continue
        wi = int(narrow_key[a])
        mid = (a + b - 1) // 2
        lon, lat = proj.ll(m["x"][mid], m["y"][mid])
        narrow.append([round(float(m["s"][a]) / 1000, 2), int(round((b - a) * step)),
                       round(float(roads.w_lo[wi]), 1), round(min(float(roads.w_hi[wi]), 99.0), 1),
                       int(roads.oneway[wi]), src_code[roads.w_src[wi]], round(float(lat), 5), round(float(lon), 5)])
    # 続いている同じ条件の区間（道の id が変わっただけ）は 1 つにまとめる
    merged: list[list] = []
    for r in narrow:
        p = merged[-1] if merged else None
        if p and p[2:6] == r[2:6] and abs(p[0] * 1000 + p[1] - r[0] * 1000) <= step * 2:
            p[1] += r[1]
        else:
            merged.append(r)
    out["narrow"] = merged
    out["unknown_km"] = round(float((hit & ~np.isfinite(lo)).sum()) * step / 1000, 2)
    out["oneway_km"] = round(float(one.sum()) * step / 1000, 2)

    def spots(values: np.ndarray, limit: float, digits: int) -> list[list]:
        res, seen = [], set()
        v = np.where(hit, values[w], np.nan)
        key = np.where(np.isfinite(v) & (v < limit), way, -1)
        for a, b in _runs(key):
            wi = int(key[a])
            if wi < 0 or b - a < MIN_RUN or wi in seen:
                continue
            seen.add(wi)
            mid = (a + b - 1) // 2
            lon, lat = proj.ll(m["x"][mid], m["y"][mid])
            res.append([round(float(values[wi]), digits), round(float(lat), 5), round(float(lon), 5), roads.name[wi]])
        return res

    out["height"] = spots(roads.maxheight, 4.1, 1)
    out["weight"] = spots(roads.maxweight, 25.0, 1)
    mot = np.where(hit, roads.motor[w], False)
    ms = np.where(hit, roads.maxspeed[w], np.nan)
    out["motor_km"] = round(float(mot.sum()) * step / 1000, 2)
    out["motor_over60_km"] = round(float((mot & ~(ms <= 60)).sum()) * step / 1000, 2)
    out["structure"] = np.where(hit, roads.bridge[w] | roads.tunnel[w], False)
    return out
