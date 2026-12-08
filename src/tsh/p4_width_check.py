"""問題4: 路線が実際に通る道の幅を、衛星画像（Esri World Imagery、30 cm）で確かめる。

道幅の判定（tsh.p4_roads）の根拠のうち、実測（measured）以外は「広いはず」という推定にすぎない。そこで:

  1. match_routes : 81 本の路線の線（網の節点を結んだもの）の節点の組から、通る道（roads.parquet の 1 行）を引き、
                    道の実際の形を 10 m ごとに区切る。route_reason_km で路線ごと・根拠ごとの長さにする
  2. sample_points: 根拠ごとに決めた数だけ、路線の上の点を長さに比例して無作為に選ぶ（種は固定）。
                    同じ道・向かいの車線の道を二重に選ばないよう、点どうしを MIN_GAP_M 以上離す
  3. render       : 点のまわりの z19 のタイルを取って切り出し、道に直交する向きに 12 m の物差しを描く
                    （10 m の目盛り付き）。画像はファイル名に番号だけを付け、根拠を見ずに目で判定する

目で見る判定は docs/p4_road_width_check_ja.md と同じ（物差し 12 m、片側 6 m × 2）:
  wide（車道 12 m 以上）/ borderline（10〜12 m）/ narrow（10 m 未満）/ not_visible（木・影で見えない）

使い方: python -m tsh.p4_width_check sample → data/processed_v2/p4_maxcov_oneway/width_check/{pieces,sample}.parquet、
        results/p4/width_check/route_reason_km.csv
        python -m tsh.p4_width_check images → data/processed_v2/p4_maxcov_oneway/width_check/img/<番号>.png（タイルは tiles/ に置く）
        python -m tsh.p4_width_check extra → bus_route の点を 12 足す（2 回目）
        画像を見て data/processed_v2/p4_maxcov_oneway/width_check/judgements.csv（id, judgement, note）に判定を書いてから
        python -m tsh.p4_width_check summary → results/p4/width_check/{width_check.csv,suspect_routes.csv,summary.json}
タイルの取得は数百枚まで・1 枚ずつ間を空ける。送るのはタイルの座標（公の地図の位置）だけ。
"""
from __future__ import annotations

import io
import json
import math
import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd

from . import common as C
from . import p4_data as _DATA

ROADS = _DATA.ROADS
ROUTES = C.RESULTS / "p4/feeder_routes.geojson"
# カバー最大化の版はここに書く（main は p4/width_check）。読むときは、ここに無いファイルは前の置き場から読む
WORK = C.PROCESSED / "p4_maxcov_oneway/width_check"
WORK_PREV = C.PROCESSED / "p4/width_check"


def _work(name: str) -> Path:
    return WORK / name if (WORK / name).exists() else WORK_PREV / name

OUT = C.RESULTS / "p4/width_check"
UTM = "EPSG:32643"
STEP_M = 10.0               # 路線を区切る長さ
MIN_GAP_M = 300.0           # 選ぶ点どうしの最小の距離
SEED = 20261205
# 根拠ごとの点の数。推定に頼る根拠を多めに、bus_route と measured は答え合わせ用に少し
# （2026-12-05 の 81 本では osm_lanes の道は通らないので 0 点になる）
QUOTAS = {"bus_gps": 28, "pwd": 16, "osm_major": 18, "osm_lanes": 8, "bus_route": 12, "measured": 8}
# measured の狭い道は路線に入らないので、路線の外から選んで目の判定の答え合わせに使う
CALIB_NARROW = 8
# 2 回目: 路線の長さの 57% を占める bus_route の点が 12 では少ないので足す（種を変え、1 回目の点から離す）
EXTRA_QUOTAS = {"bus_route": 12}
EXTRA_CROP_PX = 300         # タイルの数を抑えるため少し小さく切る（物差しは同じ）
TILE_URL = "https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}"
USER_AGENT = "Mozilla/5.0 (research script)"
ZOOM = 19
CROP_PX = 360               # z19 で約 94 m 四方
UPSCALE = 2
BAR_M = 12.0
TICK_M = 10.0
EARTH_M = 2 * math.pi * 6378137


# ---- 路線と道の対応 ----

def densify(xy: np.ndarray, step: float = STEP_M) -> pd.DataFrame:
    """折れ線（UTM の点の列）→ step ごとの小片の中点（x, y）・向き（度）・長さ。"""
    rows = []
    for (x0, y0), (x1, y1) in zip(xy[:-1], xy[1:], strict=True):
        seg = math.hypot(x1 - x0, y1 - y0)
        if seg == 0:
            continue
        n = max(1, int(math.ceil(seg / step)))
        ang = math.degrees(math.atan2(y1 - y0, x1 - x0))
        for i in range(n):
            t = (i + 0.5) / n
            rows.append((x0 + (x1 - x0) * t, y0 + (y1 - y0) * t, ang, seg / n))
    return pd.DataFrame(rows, columns=["x", "y", "angle", "len_m"])


def angle_diff(a, b):
    """向き（度）の差。上り下りは問わない（0〜90）。"""
    return np.abs((np.asarray(a) - np.asarray(b) + 90) % 180 - 90)


def edge_index(roads) -> tuple[dict, np.ndarray, np.ndarray]:
    """tsh.p4_data.road_graph と同じ網の作り方: 可の道だけ、向きを問わず、同じ節点の組では短い方。
    返り値: {frozenset((u, v)): 行番号}、節点の番号、節点の座標（UTM）。"""
    best: dict = {}
    xy: dict = {}
    el = roads.eligible.to_numpy()
    lens = roads["length"].to_numpy(float)      # roads.length は線の長さの計算（GeoDataFrame の属性）になるので列で取る
    for i, (u, v, ln, g) in enumerate(zip(roads.u, roads.v, lens, roads.geometry, strict=True)):
        if not el[i]:
            continue
        cs = g.coords
        xy.setdefault(u, cs[0])
        xy.setdefault(v, cs[-1])
        k = frozenset((u, v))
        if k not in best or ln < lens[best[k]]:
            best[k] = i
    ids = np.array(list(xy))
    return best, ids, np.array([xy[i] for i in ids])


def match_route(xy: np.ndarray, best: dict, node_ids: np.ndarray, tree, max_snap_m: float = 1.0) -> list[int]:
    """路線の線（節点の座標を結んだもの）→ 通る道の行番号の列。節点に当たらない点・道の無い組は -1。"""
    d, j = tree.query(xy)
    nodes = [node_ids[k] if dd <= max_snap_m else None for dd, k in zip(d, j, strict=True)]
    out = []
    for a, b in zip(nodes[:-1], nodes[1:], strict=True):
        if a is None or b is None or a == b:
            out.append(-1)
            continue
        out.append(best.get(frozenset((a, b)), -1))
    return out


def edge_pieces(geom, step: float = STEP_M) -> pd.DataFrame:
    """道の線（実際の形）を step ごとに区切った小片の中点・向き・長さ。"""
    n = max(1, int(math.ceil(geom.length / step)))
    ln = geom.length / n
    rows = []
    for i in range(n):
        p = geom.interpolate((i + 0.5) * ln)
        a = geom.interpolate(max((i + 0.5) * ln - 3, 0))
        b = geom.interpolate(min((i + 0.5) * ln + 3, geom.length))
        rows.append((p.x, p.y, math.degrees(math.atan2(b.y - a.y, b.x - a.x)), ln))
    return pd.DataFrame(rows, columns=["x", "y", "angle", "len_m"])


def match_routes(routes, roads) -> pd.DataFrame:
    """路線ごとの小片（route, x, y, angle, len_m, edge, reason, eligible）。routes・roads は UTM。
    道が見つからない区間（-1）は路線の線のまま区切って reason = unmatched にする。"""
    from scipy.spatial import cKDTree
    best, ids, nxy = edge_index(roads)
    tree = cKDTree(nxy)
    geoms = roads.geometry.values
    parts = []
    for name, geom in zip(routes.route, routes.geometry, strict=True):
        xy = np.asarray(geom.coords)[:, :2]
        for k, e in enumerate(match_route(xy, best, ids, tree)):
            p = edge_pieces(geoms[e]) if e >= 0 else densify(xy[k:k + 2])
            parts.append(p.assign(route=name, edge=e))
    p = pd.concat(parts, ignore_index=True)
    hit = p.edge >= 0
    p["reason"] = np.where(hit, roads.reason.to_numpy()[p.edge.clip(lower=0)], "unmatched")
    p["eligible"] = hit & roads.eligible.to_numpy()[p.edge.clip(lower=0)]
    return p


def route_reason_km(pieces: pd.DataFrame) -> pd.DataFrame:
    """路線 × 根拠の長さ（km）の表。最後の列は合計。"""
    t = pieces.pivot_table(index="route", columns="reason", values="len_m", aggfunc="sum", fill_value=0) / 1000
    t["total"] = t.sum(axis=1)
    return t.round(2)


# ---- 標本 ----

def sample_points(pieces: pd.DataFrame, quotas: dict, seed: int = SEED, min_gap: float = MIN_GAP_M,
                  max_tries: int = 5000, avoid=None) -> pd.DataFrame:
    """根拠ごとに quotas の数だけ小片を選ぶ。長さに比例した無作為抽出で、選んだ点どうしは min_gap 以上離す
    （同じ道・向かいの車線を二重に数えない）。avoid（[(x, y), ...]）は既に選んだ点。足りなければあるだけ返す。"""
    rng = np.random.default_rng(seed)
    chosen: list[int] = []
    xy: list[tuple[float, float]] = [tuple(a) for a in (avoid if avoid is not None else [])]
    for reason, n in quotas.items():
        cand = pieces.index[pieces.reason == reason].to_numpy()
        if len(cand) == 0:
            continue
        w = pieces.loc[cand, "len_m"].to_numpy(float)
        order = rng.choice(cand, size=min(len(cand), max_tries), replace=False, p=w / w.sum())
        got = 0
        for i in order:
            if got >= n:
                break
            x, y = pieces.at[i, "x"], pieces.at[i, "y"]
            if any(math.hypot(x - a, y - b) < min_gap for a, b in xy):
                continue
            chosen.append(i)
            xy.append((x, y))
            got += 1
    return pieces.loc[chosen].reset_index(drop=True)


def offroute_calibration(roads, n: int, seed: int = SEED, min_gap: float = MIN_GAP_M) -> pd.DataFrame:
    """路線の外の、実測で狭い道（measured で不可）から n 本。目の判定が狭い道を狭いと言えるかの答え合わせ用。"""
    import shapely
    m = roads[(roads.reason == "measured") & ~roads.eligible]
    if len(m) == 0:
        return pd.DataFrame(columns=["route", "x", "y", "angle", "len_m", "edge", "reason", "eligible"])
    mid = shapely.line_interpolate_point(m.geometry.values, 0.5, normalized=True)
    a = shapely.line_interpolate_point(m.geometry.values, 0.4, normalized=True)
    b = shapely.line_interpolate_point(m.geometry.values, 0.6, normalized=True)
    p = pd.DataFrame({"route": "", "x": shapely.get_x(mid), "y": shapely.get_y(mid),
                      "angle": np.degrees(np.arctan2(shapely.get_y(b) - shapely.get_y(a),
                                                     shapely.get_x(b) - shapely.get_x(a))),
                      "len_m": m["length"].to_numpy(float), "edge": m.index.to_numpy(), "reason": "measured_narrow",
                      "eligible": False})
    return sample_points(p, {"measured_narrow": n}, seed=seed, min_gap=min_gap)


# ---- タイルと物差し ----

def meters_per_pixel(lat: float, z: int) -> float:
    """Web メルカトルの z の 1 画素の地上の長さ（m）。"""
    return EARTH_M * math.cos(math.radians(lat)) / (256 * 2 ** z)


def lonlat_to_pixel(lon: float, lat: float, z: int) -> tuple[float, float]:
    """経度・緯度 → z の全体画素座標（x は東、y は南向き）。"""
    n = 256 * 2 ** z
    x = (lon + 180) / 360 * n
    s = math.sin(math.radians(lat))
    y = (0.5 - math.log((1 + s) / (1 - s)) / (4 * math.pi)) * n
    return x, y


def tiles_for_window(px: float, py: float, half: int) -> list[tuple[int, int]]:
    """全体画素座標 (px, py) を中心に一辺 2*half の窓を覆うタイル (tx, ty) の一覧。"""
    x0, x1 = int((px - half) // 256), int((px + half - 1) // 256)
    y0, y1 = int((py - half) // 256), int((py + half - 1) // 256)
    return [(tx, ty) for ty in range(y0, y1 + 1) for tx in range(x0, x1 + 1)]


def scale_bar(cx: float, cy: float, road_angle_deg: float, length_m: float, m_per_px: float):
    """画像の (cx, cy) を中心に、道に直交する向きの長さ length_m の線分の両端（画像座標、y は下向き）。
    road_angle_deg は UTM での道の向き（東から反時計回り、度）。"""
    half = length_m / m_per_px / 2
    a = math.radians(road_angle_deg + 90)
    dx, dy = math.cos(a) * half, -math.sin(a) * half     # 画像では y が下向き
    return (cx - dx, cy - dy), (cx + dx, cy + dy)


def fetch_tile(z: int, tx: int, ty: int, cache: Path, session=None, pause_s: float = 0.4) -> bytes:
    """タイルを取る（cache に既にあればそれを使う）。"""
    f = cache / f"{z}_{tx}_{ty}.jpg"
    if f.exists():
        return f.read_bytes()
    import requests
    s = session or requests
    r = s.get(TILE_URL.format(z=z, x=tx, y=ty), headers={"User-Agent": USER_AGENT}, timeout=30)
    r.raise_for_status()
    cache.mkdir(parents=True, exist_ok=True)
    f.write_bytes(r.content)
    time.sleep(pause_s)
    return r.content


def render(lon: float, lat: float, road_angle: float, out: Path, cache: Path, session=None,
           z: int = ZOOM, crop: int = CROP_PX, scale: int = UPSCALE) -> Path:
    """点のまわりを切り出して 12 m の物差し（道に直交、10 m に目盛り）を描いた画像を保存する。"""
    from PIL import Image, ImageDraw
    px, py = lonlat_to_pixel(lon, lat, z)
    half = crop // 2
    tiles = tiles_for_window(px, py, half)
    tx0, ty0 = min(t[0] for t in tiles), min(t[1] for t in tiles)
    w = (max(t[0] for t in tiles) - tx0 + 1) * 256
    h = (max(t[1] for t in tiles) - ty0 + 1) * 256
    canvas = Image.new("RGB", (w, h))
    for tx, ty in tiles:
        canvas.paste(Image.open(io.BytesIO(fetch_tile(z, tx, ty, cache, session))).convert("RGB"),
                     ((tx - tx0) * 256, (ty - ty0) * 256))
    lx, ly = px - tx0 * 256, py - ty0 * 256
    img = canvas.crop((int(lx - half), int(ly - half), int(lx - half) + crop, int(ly - half) + crop))
    img = img.resize((crop * scale, crop * scale), Image.LANCZOS)
    d = ImageDraw.Draw(img)
    mpp = meters_per_pixel(lat, z) / scale
    c = crop * scale / 2
    # 中心の物差しと、道に沿って ±25 m ずらした物差し（中心が木で隠れても比べられるように）
    for off in (0.0, -25.0, 25.0):
        a = math.radians(road_angle)
        ox, oy = math.cos(a) * off / mpp, -math.sin(a) * off / mpp
        p0, p1 = scale_bar(c + ox, c + oy, road_angle, BAR_M, mpp)
        d.line([p0, p1], fill=(255, 230, 0), width=2)
        for q in (p0, p1):
            d.ellipse([q[0] - 4, q[1] - 4, q[0] + 4, q[1] + 4], outline=(255, 0, 0), width=2)
        t0, t1 = scale_bar(c + ox, c + oy, road_angle, TICK_M, mpp)
        for q in (t0, t1):
            d.ellipse([q[0] - 2, q[1] - 2, q[0] + 2, q[1] + 2], fill=(0, 255, 255))
    d.text((8, 8), f"bar 12 m (cyan dots 10 m)  z{z}  {mpp * crop * scale:.0f} m wide", fill=(255, 255, 255))
    out.parent.mkdir(parents=True, exist_ok=True)
    img.save(out)
    return out


# ---- 集計 ----

JUDGEMENTS = ("wide", "borderline", "narrow", "not_visible")
# 衛星画像で狭い道が多かった組（2026-12-05 の判定から）。路線ごとにこの上の長さを数えて、疑わしい路線を挙げる
SUSPECT_MINOR = {"residential", "unclassified", "living_street", "service"}


def share_table(m: pd.DataFrame) -> pd.DataFrame:
    """根拠 × 判定の点の数と、見えた点のうちの割合（%）。m: reason, judgement。"""
    t = pd.crosstab(m.reason, m.judgement).reindex(columns=list(JUDGEMENTS), fill_value=0)
    vis = t[["wide", "borderline", "narrow"]].sum(axis=1)
    for c in ("wide", "borderline", "narrow"):
        t[f"{c}_%"] = (t[c] / vis.where(vis > 0) * 100).round(0)
    t["visible"] = vis
    return t


def road_class(highway) -> str:
    """OSM の道の種類 → major（motorway / trunk / primary / secondary とランプ）か minor。"""
    return "major" if any(h in str(highway) for h in ("motorway", "trunk", "primary", "secondary")) else "minor"


def narrow_km(m: pd.DataFrame, km: dict, n_boot: int = 2000, seed: int = SEED, key: str = "reason") -> pd.DataFrame:
    """組（key の列、既定は根拠）ごとに「見えた点のうち狭い（と、狭いか境目）の割合 × 路線の長さ」で狭い長さを
    見積もる。点を組の中で復元抽出し直して 90% の幅も出す。km: 組 → 路線の km。"""
    rng = np.random.default_rng(seed)
    rows = []
    boots = np.zeros((n_boot, 2))
    for reason, total in km.items():
        j = m.loc[(m[key] == reason) & m.judgement.isin(["wide", "borderline", "narrow"]), "judgement"].to_numpy()
        if len(j) == 0:
            rows.append({"reason": reason, "route_km": total, "visible": 0})
            continue
        nar, bor = (j == "narrow"), (j == "borderline")
        rows.append({"reason": reason, "route_km": round(total, 1), "visible": len(j),
                     "narrow_km": round(total * nar.mean(), 1),
                     "narrow_or_border_km": round(total * (nar | bor).mean(), 1)})
        idx = rng.integers(0, len(j), size=(n_boot, len(j)))
        boots[:, 0] += total * nar[idx].mean(axis=1)
        boots[:, 1] += total * (nar | bor)[idx].mean(axis=1)
    t = pd.DataFrame(rows).set_index("reason")
    t.loc["all", ["route_km", "narrow_km", "narrow_or_border_km"]] = t[["route_km", "narrow_km",
                                                                        "narrow_or_border_km"]].sum().round(1)
    t.loc["all", "visible"] = t.visible.sum()
    t.attrs["ci90"] = {"narrow_km": np.percentile(boots[:, 0], [5, 95]).round(1).tolist(),
                       "narrow_or_border_km": np.percentile(boots[:, 1], [5, 95]).round(1).tolist()}
    return t


def suspect_km(pieces: pd.DataFrame, roads) -> pd.DataFrame:
    """路線ごとの、狭い道が多かった組の上の長さ（km）。
      gps_minor : bus_gps のうち住宅地の道など（並行する本線のバスの GPS が 12 m 以内に入って可になった道が多い）
      pwd       : PWD の台帳で広い道（路線が使う所は三次の道が多く、半分は狭く見えた）
      major_nobus: osm_major のうち、バスの GPS が 1 台も無い道（郊外で村の道が secondary になっている所）"""
    e = roads.iloc[pieces.edge.clip(lower=0).to_numpy()]
    hw = e.highway.astype(str).to_numpy()
    veh = e.bus_gps_vehicles.fillna(0).to_numpy()
    r = pieces.reason.to_numpy()
    flags = {"gps_minor": (r == "bus_gps") & np.isin(hw, list(SUSPECT_MINOR)),
             "pwd": r == "pwd",
             "major_nobus": (r == "osm_major") & (veh == 0)}
    out = pd.DataFrame({k: pieces.len_m.where(v, 0) for k, v in flags.items()}).assign(route=pieces.route)
    t = out.groupby("route").sum() / 1000
    t["suspect_km"] = t.sum(axis=1)
    t["route_km"] = pieces.groupby("route").len_m.sum() / 1000
    return t.round(2).sort_values("suspect_km", ascending=False)


def run_summary() -> dict:
    """判定（WORK/judgements.csv: id, judgement, note）と標本を結んで、results に表を書く。"""
    import geopandas as gpd
    s = pd.read_parquet(_work("sample.parquet"))
    j = pd.read_csv(_work("judgements.csv"))
    m = s.merge(j, on="id", how="inner")
    OUT.mkdir(parents=True, exist_ok=True)
    # コミットする表には公の情報（座標・OSM・PWD）と判定だけを入れる。Papli の値・GPS の台数は入れない（利用条件）
    cols = ["id", "lat", "lon", "routes", "reason", "highway", "lanes", "pwd_row_m", "pwd_lanes", "judgement", "note"]
    m[cols].sort_values("id").to_csv(OUT / "width_check.csv", index=False, encoding="utf-8")
    pieces = pd.read_parquet(_work("pieces.parquet"))
    km = (pieces.groupby("reason").len_m.sum() / 1000).to_dict()
    nk = narrow_km(m[m.reason != "measured_narrow"], {k: v for k, v in km.items() if k != "measured"})
    roads = gpd.read_parquet(ROADS).reset_index(drop=True)
    # 根拠 × 道の種類（major / minor）で層を分け直した見積もり
    # （点は根拠の中で長さに比例して選んだので、ほぼ同じになるはず）
    pieces["stratum"] = pieces.reason + "/" + roads.highway.iloc[pieces.edge.clip(lower=0)].map(road_class).to_numpy()
    m["stratum"] = m.reason + "/" + m.highway.map(road_class)
    km2 = (pieces[pieces.reason != "measured"].groupby("stratum").len_m.sum() / 1000).to_dict()
    nk2 = narrow_km(m[m.reason != "measured_narrow"], km2, key="stratum")
    sus = suspect_km(pieces, roads)
    sus.to_csv(OUT / "suspect_routes.csv", encoding="utf-8")
    out = {"points": len(m), "share": share_table(m).reset_index().to_dict("records"),
           "route_km_by_reason": {k: round(v, 1) for k, v in km.items()},
           "narrow_km": nk.reset_index().to_dict("records"), "narrow_km_ci90": nk.attrs["ci90"],
           "narrow_km_by_stratum": nk2.reset_index().to_dict("records"), "narrow_km_by_stratum_ci90": nk2.attrs["ci90"],
           "suspect_km_total": sus[["gps_minor", "pwd", "major_nobus", "suspect_km"]].sum().round(1).to_dict()}
    (OUT / "summary.json").write_text(json.dumps(out, ensure_ascii=False, indent=1, default=float), encoding="utf-8")
    return out


# ---- 実行 ----

def run_sample() -> pd.DataFrame:
    import geopandas as gpd
    roads = gpd.read_parquet(ROADS).to_crs(UTM).reset_index(drop=True)
    routes = gpd.read_file(ROUTES).to_crs(UTM)
    pieces = match_routes(routes, roads)
    OUT.mkdir(parents=True, exist_ok=True)
    WORK.mkdir(parents=True, exist_ok=True)
    route_reason_km(pieces).to_csv(OUT / "route_reason_km.csv", encoding="utf-8")
    pieces.to_parquet(WORK / "pieces.parquet", index=False)
    # 小片の重なり（往復の路線は同じ道を 2 度通る）はそのまま。長さは路線の走る距離として数える
    s = sample_points(pieces, QUOTAS)
    s = pd.concat([s, offroute_calibration(roads, CALIB_NARROW)], ignore_index=True)
    s = _annotate(s, pieces, roads)
    # 判定のときに根拠が分からないよう、番号は根拠と関係なく混ぜて振る
    s = s.sample(frac=1, random_state=SEED).reset_index(drop=True)
    s.insert(0, "id", [f"p{i:03d}" for i in range(len(s))])
    s.to_parquet(WORK / "sample.parquet", index=False)
    return s


def _annotate(s: pd.DataFrame, pieces: pd.DataFrame, roads) -> pd.DataFrame:
    """標本に、同じ点を通る路線・道の属性・緯度経度を足す。"""
    import geopandas as gpd
    s = s.copy()
    s["routes"] = [";".join(sorted(set(pieces.route[np.hypot(pieces.x - x, pieces.y - y) < 15])))
                   for x, y in zip(s.x, s.y, strict=True)]
    e = roads.loc[s.edge.to_numpy()]
    for c in ("highway", "lanes", "papli_ft", "bus_gps_vehicles", "pwd_row_m", "pwd_lanes"):
        s[c] = e[c].to_numpy()
    ll = gpd.GeoSeries.from_xy(s.x, s.y, crs=UTM).to_crs("EPSG:4326")
    s["lon"], s["lat"] = ll.x.round(6), ll.y.round(6)
    return s


def run_extra() -> pd.DataFrame:
    """2 回目の標本（EXTRA_QUOTAS）を足して画像を作る。番号は 1 回目の続き（根拠と関係なく混ぜる）。"""
    import geopandas as gpd
    import requests
    s = pd.read_parquet(_work("sample.parquet"))
    if "round" in s and (s["round"] == 2).any():
        return s
    pieces = pd.read_parquet(_work("pieces.parquet"))
    roads = gpd.read_parquet(ROADS).reset_index(drop=True)
    x = sample_points(pieces, EXTRA_QUOTAS, seed=SEED + 1, avoid=list(zip(s.x, s.y, strict=True)))
    x = _annotate(x, pieces, roads).sample(frac=1, random_state=SEED + 1).reset_index(drop=True)
    x.insert(0, "id", [f"p{len(s) + i:03d}" for i in range(len(x))])
    s = pd.concat([s.assign(round=1), x.assign(round=2)], ignore_index=True)
    s.to_parquet(WORK / "sample.parquet", index=False)
    with requests.Session() as sess:
        for r in x.itertuples():
            render(r.lon, r.lat, r.angle, WORK / "img" / f"{r.id}.png", WORK / "tiles", sess, crop=EXTRA_CROP_PX)
    return s


def run_images() -> None:
    import requests
    s = pd.read_parquet(_work("sample.parquet"))
    with requests.Session() as sess:
        for r in s.itertuples():
            out = WORK / "img" / f"{r.id}.png"
            if not out.exists():
                render(r.lon, r.lat, r.angle, out, WORK / "tiles", sess)
    print(f"{len(s)} 枚、タイル {len(list((WORK / 'tiles').glob('*.jpg')))} 枚", flush=True)


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    cmd = sys.argv[1] if len(sys.argv) > 1 else "sample"
    if cmd == "sample":
        s = run_sample()
        print(s.reason.value_counts().to_string(), flush=True)
    elif cmd == "images":
        run_images()
    elif cmd == "extra":
        print(run_extra().groupby("round").reason.value_counts().to_string(), flush=True)
    elif cmd == "summary":
        print(json.dumps(run_summary(), ensure_ascii=False, indent=1, default=float), flush=True)


if __name__ == "__main__":
    main()
