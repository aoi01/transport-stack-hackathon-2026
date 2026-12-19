"""既存バス路線の EV 化シミュレータ: 国土地理院の標高タイルから、路線に沿った標高と上り・下りの合計を出す。

標高タイルの決まり（PNG の画素 → 標高、無効値、種類ごとのズーム）は国土地理院の公式の説明に従う:
  https://maps.gsi.go.jp/development/demtile.html （標高タイルの詳細仕様）
  https://maps.gsi.go.jp/development/ichiran.html （地理院タイル一覧。DEM5A・5B・5C はズーム 15、DEM10B は 14 まで）
  x = 2^16 R + 2^8 G + B、x < 2^23 なら標高 = 0.01 x、x > 2^23 なら 0.01 (x − 2^24)、x = 2^23 は無効。
出典の書き方: 「国土地理院 標高タイル（基盤地図情報数値標高モデル）」。

  python -m tsh.evr_dem …  は無い。evr_build から Dem(...).sample(経度, 緯度) を呼ぶ。
"""
from __future__ import annotations

import io
import math
from pathlib import Path

import numpy as np

# 引く順番: 航空レーザー 5 m（A）→ 写真測量 5 m（B・C）→ 10 m（B）。(種類, ズーム)
LAYERS = (("dem5a_png", 15), ("dem5b_png", 15), ("dem5c_png", 15), ("dem10b_png", 14))
URL = "https://cyberjapandata.gsi.go.jp/xyz/{kind}/{z}/{x}/{y}.png"
UA = {"User-Agent": "evr-sim/0.1 (bus route EV replacement study)"}


def decode_png(rgb: np.ndarray) -> np.ndarray:
    """標高タイルの画素（…, 3）→ 標高（m）。無効の画素は NaN。"""
    r, g, b = (rgb[..., i].astype(np.int64) for i in range(3))
    x = r * 65536 + g * 256 + b
    h = np.where(x < 2 ** 23, x, x - 2 ** 24).astype(float) * 0.01
    h[x == 2 ** 23] = np.nan
    return h


def tile_xy(lon: np.ndarray, lat: np.ndarray, z: int) -> tuple[np.ndarray, np.ndarray]:
    """経緯度 → タイル座標（小数つき）。Web メルカトルの XYZ タイル。"""
    n = 2 ** z
    x = (np.asarray(lon, float) + 180.0) / 360.0 * n
    y = (1 - np.arcsinh(np.tan(np.radians(np.asarray(lat, float)))) / np.pi) / 2 * n
    return x, y


class Dem:
    """標高タイルを cache_dir に保存しながら引く。online=False のときは保存済みのタイルだけを使う。"""

    def __init__(self, cache_dir: str | Path, online: bool = True):
        self.dir = Path(cache_dir)
        self.online = online
        self.mem: dict[tuple[str, int, int, int], np.ndarray | None] = {}
        self.stats = {k: 0 for k, _ in LAYERS}
        self.stats["missing"] = 0

    def _tile(self, kind: str, z: int, x: int, y: int) -> np.ndarray | None:
        key = (kind, z, x, y)
        if key in self.mem:
            return self.mem[key]
        from PIL import Image
        p = self.dir / kind / f"{z}_{x}_{y}.png"
        img = None
        if p.exists():
            if p.stat().st_size:
                img = decode_png(np.asarray(Image.open(p).convert("RGB")))
        elif self.online:
            import requests
            p.parent.mkdir(parents=True, exist_ok=True)
            r = requests.get(URL.format(kind=kind, z=z, x=x, y=y), headers=UA, timeout=30)
            if r.status_code == 404:
                p.write_bytes(b"")                 # このタイルは無い、という印
            else:
                r.raise_for_status()
                p.write_bytes(r.content)
                img = decode_png(np.asarray(Image.open(io.BytesIO(r.content)).convert("RGB")))
        self.mem[key] = img
        return img

    def sample(self, lon, lat) -> np.ndarray:
        """点ごとの標高（m）。どの種類のタイルにも無い点は NaN。"""
        lon, lat = np.asarray(lon, float), np.asarray(lat, float)
        out = np.full(lon.shape, np.nan)
        for kind, z in LAYERS:
            todo = np.flatnonzero(np.isnan(out))
            if not len(todo):
                break
            tx, ty = tile_xy(lon[todo], lat[todo], z)
            ix, iy = np.floor(tx).astype(int), np.floor(ty).astype(int)
            px = np.clip(((tx - ix) * 256).astype(int), 0, 255)
            py = np.clip(((ty - iy) * 256).astype(int), 0, 255)
            for kx, ky in set(zip(ix.tolist(), iy.tolist())):
                img = self._tile(kind, z, kx, ky)
                if img is None:
                    continue
                m = (ix == kx) & (iy == ky)
                v = img[py[m], px[m]]
                out[todo[m]] = v
                self.stats[kind] += int(np.isfinite(v).sum())
        self.stats["missing"] += int(np.isnan(out).sum())
        return out


# ---------------------------------------------------------------- 標高の列 → 上り・下り

def fill_nan(z: np.ndarray) -> np.ndarray:
    """NaN を前後の値から直線で埋める。全部 NaN なら 0。"""
    z = np.asarray(z, float).copy()
    ok = np.isfinite(z)
    if not ok.any():
        return np.zeros_like(z)
    i = np.arange(len(z))
    z[~ok] = np.interp(i[~ok], i[ok], z[ok])
    return z


def bridge_over(z: np.ndarray, mask: np.ndarray) -> np.ndarray:
    """橋・トンネルの区間（mask = True）は、地面の標高ではなく、区間の入口と出口を直線で結んだ高さにする。
    標高タイルは地面の高さなので、谷を橋で渡る・丘をトンネルで抜ける区間をそのまま使うと、上り下りを数えすぎる。"""
    z = np.asarray(z, float).copy()
    mask = np.asarray(mask, bool)
    if not mask.any() or mask.all():
        return z
    i = np.arange(len(z))
    z[mask] = np.interp(i[mask], i[~mask], z[~mask])
    return z


def smooth(z: np.ndarray, window: int) -> np.ndarray:
    """移動平均（端は短い窓）。window は点の数。"""
    z = np.asarray(z, float)
    if window <= 1 or len(z) < 3:
        return z.copy()
    window = min(window | 1, len(z) if len(z) % 2 else len(z) - 1)     # 奇数にする
    k = window // 2
    c = np.concatenate([[0.0], np.cumsum(z)])
    lo = np.clip(np.arange(len(z)) - k, 0, len(z))
    hi = np.clip(np.arange(len(z)) + k + 1, 0, len(z))
    return (c[hi] - c[lo]) / (hi - lo)


def climb(z: np.ndarray, threshold: float = 2.0) -> tuple[float, float]:
    """上りの合計と下りの合計（m）。threshold より小さい上下は数えない（標高の細かい誤差を坂と数えないため）。"""
    z = np.asarray(z, float)
    if len(z) < 2:
        return 0.0, 0.0
    up = down = 0.0
    ref = float(z[0])
    for v in z[1:]:
        d = float(v) - ref
        if abs(d) >= threshold:
            if d > 0:
                up += d
            else:
                down -= d
            ref = float(v)
    return up, down


def max_grade(z: np.ndarray, step: float, span: float = 100.0) -> float:
    """span（m）あたりの勾配のいちばん大きい値（絶対値。0.08 = 8%）。"""
    z = np.asarray(z, float)
    k = max(1, int(round(span / step)))
    if len(z) <= k:
        return float(abs(z[-1] - z[0]) / max(step * (len(z) - 1), 1.0)) if len(z) > 1 else 0.0
    return float(np.max(np.abs(z[k:] - z[:-k])) / (k * step))


def profile(z_raw: np.ndarray, structure: np.ndarray | None, step: float, smooth_m: float = 75.0) -> np.ndarray:
    """標高の列を、穴を埋め、橋・トンネルをならし、smooth_m の移動平均をかけた列にする。"""
    z = fill_nan(z_raw)
    if structure is not None:
        z = bridge_over(z, structure)
    return smooth(z, max(1, int(math.ceil(smooth_m / step))))
