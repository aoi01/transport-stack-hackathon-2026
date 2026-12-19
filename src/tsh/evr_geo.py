"""既存バス路線の EV 化シミュレータ（evr_*）: 距離・投影・線の符号化などの小さな道具。

外部ライブラリは numpy だけ。市の大きさ（数十 km）なら、基準点のまわりの正距円筒図法で距離の誤差は 0.1% 未満。
"""
from __future__ import annotations

import math

import numpy as np

R_EARTH = 6371008.8          # 地球の平均半径（m）


def haversine_m(lon1, lat1, lon2, lat2):
    """2 点間の大円距離（m）。配列でも動く。"""
    lon1, lat1, lon2, lat2 = (np.radians(np.asarray(v, float)) for v in (lon1, lat1, lon2, lat2))
    a = np.sin((lat2 - lat1) / 2) ** 2 + np.cos(lat1) * np.cos(lat2) * np.sin((lon2 - lon1) / 2) ** 2
    return 2 * R_EARTH * np.arcsin(np.sqrt(a))


class Proj:
    """基準点 (lon0, lat0) のまわりの平面（m）。x は東、y は北。"""

    def __init__(self, lon0: float, lat0: float):
        self.lon0, self.lat0 = float(lon0), float(lat0)
        self.kx = math.radians(1.0) * R_EARTH * math.cos(math.radians(lat0))
        self.ky = math.radians(1.0) * R_EARTH

    def xy(self, lon, lat):
        return (np.asarray(lon, float) - self.lon0) * self.kx, (np.asarray(lat, float) - self.lat0) * self.ky

    def ll(self, x, y):
        return np.asarray(x, float) / self.kx + self.lon0, np.asarray(y, float) / self.ky + self.lat0


def cumlen(x: np.ndarray, y: np.ndarray) -> np.ndarray:
    """折れ線の頂点ごとの累積距離（m）。先頭は 0。"""
    d = np.hypot(np.diff(x), np.diff(y))
    return np.concatenate([[0.0], np.cumsum(d)])


def resample(x: np.ndarray, y: np.ndarray, step: float) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """折れ線を step（m）ごとの点に取り直す。返り値: (x, y, 始点からの距離)。終点は必ず含む。"""
    s = cumlen(x, y)
    total = float(s[-1])
    if total <= 0:
        return x[:1].copy(), y[:1].copy(), np.zeros(1)
    n = max(1, int(math.ceil(total / step)))
    t = np.linspace(0.0, total, n + 1)
    return np.interp(t, s, x), np.interp(t, s, y), t


def bearing_deg(x: np.ndarray, y: np.ndarray) -> np.ndarray:
    """取り直した点ごとの進む向き（度、0〜360。東が 0、反時計回り）。端は隣の区間の向き。"""
    if len(x) < 2:
        return np.zeros(len(x))
    dx, dy = np.gradient(x), np.gradient(y)
    return np.degrees(np.arctan2(dy, dx)) % 360.0


def angle_diff_undirected(a, b):
    """向きの差（度、0〜90）。逆向きは同じ向きとして数える（道の線は描いた向きが任意なので）。"""
    d = np.abs((np.asarray(a, float) - np.asarray(b, float)) % 180.0)
    return np.minimum(d, 180.0 - d)


def simplify(x: np.ndarray, y: np.ndarray, tol: float) -> np.ndarray:
    """Douglas–Peucker 法で折れ線を単純化する。残す頂点の添字を返す（再帰を使わない実装）。"""
    n = len(x)
    if n <= 2:
        return np.arange(n)
    keep = np.zeros(n, bool)
    keep[0] = keep[-1] = True
    stack = [(0, n - 1)]
    while stack:
        a, b = stack.pop()
        if b <= a + 1:
            continue
        ax, ay, bx, by = x[a], y[a], x[b], y[b]
        px, py = x[a + 1:b], y[a + 1:b]
        dx, dy = bx - ax, by - ay
        L2 = dx * dx + dy * dy
        if L2 == 0:
            d = np.hypot(px - ax, py - ay)
        else:
            t = np.clip(((px - ax) * dx + (py - ay) * dy) / L2, 0, 1)
            d = np.hypot(px - (ax + t * dx), py - (ay + t * dy))
        i = int(np.argmax(d))
        if d[i] > tol:
            k = a + 1 + i
            keep[k] = True
            stack.append((a, k))
            stack.append((k, b))
    return np.flatnonzero(keep)


def encode_polyline(lats, lons, precision: int = 5) -> str:
    """Google の Encoded Polyline Algorithm Format で線を文字列にする（精度 5 桁 ≒ 1 m）。
    仕様: https://developers.google.com/maps/documentation/utilities/polylinealgorithm"""
    f = 10 ** precision
    out = []
    prev_lat = prev_lon = 0
    for la, lo in zip(lats, lons):
        ila, ilo = int(round(float(la) * f)), int(round(float(lo) * f))
        for v in (ila - prev_lat, ilo - prev_lon):
            v = ~(v << 1) if v < 0 else (v << 1)
            while v >= 0x20:
                out.append(chr((0x20 | (v & 0x1F)) + 63))
                v >>= 5
            out.append(chr(v + 63))
        prev_lat, prev_lon = ila, ilo
    return "".join(out)


def decode_polyline(s: str, precision: int = 5) -> list[tuple[float, float]]:
    """encode_polyline の逆。返り値は (緯度, 経度) の列。"""
    f = 10 ** precision
    out, i, lat, lon = [], 0, 0, 0
    while i < len(s):
        for k in range(2):
            shift = result = 0
            while True:
                b = ord(s[i]) - 63
                i += 1
                result |= (b & 0x1F) << shift
                shift += 5
                if b < 0x20:
                    break
            d = ~(result >> 1) if result & 1 else (result >> 1)
            if k == 0:
                lat += d
            else:
                lon += d
        out.append((lat / f, lon / f))
    return out
