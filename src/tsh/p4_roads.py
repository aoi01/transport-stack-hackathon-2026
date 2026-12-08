"""問題4: フィーダーバスが使ってよい道（片側 6 m より広い道）の判定。

デリー全体の道幅の公的なデータは無い。OpenStreetMap の道幅（width）は距離の 0.5%、車線（lanes）は 10% にしか
入っていない（Rajiv Chowk 周り 3.5 km、2026-12-01）。そこで根拠の強い順に 4 段階で決める（classify）:

  1. measured  : Papli AI の道幅の実測（Delhi Transport Stack「Delhi Road: Static Data」、約 7.7 万地点）が
                 その道に MIN_PAPLI_POINTS 点以上ある → 中央値が 19.7 ft（6 m）以上なら可、未満なら不可
  2. bus_route / bus_gps : 実測が無く、今の DTC / クラスターバスが走っている道 → 可（12 m バスが実際に走る）。
                 bus_route は GTFS の shapes、bus_gps は 2026-10 のバスの GPS の点（GPS_MIN_VEHICLES 台以上）
  3. pwd       : PWD（ROW 60 ft 以上の道を管理）の台帳の道（tsh.p4_pwd）で、車線 PWD_MIN_LANES 以上、
                 車線が無ければ ROW PWD_MIN_ROW_M 以上 → 可。PWD で狭い道は 4. に任せる（狭い方の値は当てにならない）
  4. osm_major / osm_lanes / osm_minor : どれも無い → OSM の幹線（trunk / primary / secondary とランプ）か
                 車線 4 以上なら可、それ以外（三次・住宅地の道など）は不可。PWD の台帳に無い道は ROW 60 ft
                 未満のことが多いので、住宅地の道を不可にするのは PWD の区切りとも合う

どの段がどれだけ当たるかは evaluate（Papli の実測を正解にした答え合わせ）で測る（python -m tsh.p4_roads --eval）。

Papli のデータの注意:
  - 座標は画像の URL（.../image/<緯度>/<経度>/<id>）の方を使う。lat / long の列は行がずれている
    （近い地点どうしの道幅の相関が lat/long で 0.42、URL の座標で 0.98）
  - 道幅は 25 ft（7.6 m）付近で頭打ち。走った道の片側の幅を測っているとみなす。空欄（26%）は使わない

使い方: python -m tsh.p4_roads → data/processed_v2/p4_maxcov_oneway/roads.parquet（カバー最大化の版。main は p4/）、results/p4/roads_summary.json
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
OUT = C.PROCESSED / "p4_maxcov_oneway"     # カバー最大化の版の置き場（main は p4/。tsh.p4_data.ROADS はここを先に読む）
RESULTS = C.RESULTS / "p4"
UTM = "EPSG:32643"           # UTM 43N（デリー）
MIN_WIDTH_FT = 6 / 0.3048    # 片側 6 m = 19.69 ft
MIN_PAPLI_POINTS = 3
PAPLI_MAX_DIST_M = 15
MAJOR = {"motorway", "trunk", "primary", "secondary"}
MAJOR |= {f"{h}_link" for h in list(MAJOR)}
MIN_LANES = 4
PWD_MIN_LANES = 4            # 1 車線 3.5 m とすると片側 2 車線で 7 m
PWD_MIN_ROW_M = 24.0         # 車線が無いとき。車道は ROW のおよそ半分（歩道・分離帯・側溝を除く）とみなす
PWD_MAX_DIST_M = 20          # PWD の線（手で引いたもの）と OSM の道の中点の距離
PWD_MAX_ANGLE = 30           # 向きの差（度）。交差する道に当てないため
# PWD の線は幹線 1 本を手で引いたもの。並行する側道・住宅地の道・歩道にも当たってしまうので、これらには使わない
# （Overture＝OSM で確認、2026-12-03: PWD に当たった 1,181 km のうち residential 150 km、service 31 km、footway 36 km）
PWD_SKIP = {"residential", "service", "living_street", "footway", "cycleway", "path", "pedestrian", "track", "steps"}
GPS_MAX_DIST_M = 12
GPS_MIN_VEHICLES = 3
GPS_SAMPLE_EVERY = 5         # GPS の点を 5 つに 1 つだけ使う（1 日あたり数百万点あるため）
GPS = C.GPS
# 衛星画像で 81 路線の道を確かめた結果（docs/p4_route_width_check.md、2026-12-05）で厳しくした規則:
#  - 細い道の分類ではバスの GPS だけを根拠にしない（住宅地の道は見えた 6 地点すべて狭く、並行するバス通りの
#    GPS の点が紛れ込む例もあった）
#  - 三次・分類なしの道では、PWD は ROW 30 m 以上かつ 6 車線以上のときだけ使う（15 地点で広いのは 1 地点）
#  - OSM の secondary は、バスの GPS が 1 台でも通った道だけ幹線とみなす（バスの通らない secondary は狭かった）
GPS_SKIP = {"residential", "unclassified", "living_street", "service", "track", "road"}
PWD_MINOR = {"tertiary", "tertiary_link", "unclassified"}
PWD_MINOR_ROW_M = 30.0
PWD_MINOR_LANES = 6
SECONDARY = {"secondary", "secondary_link"}
# 実験（docs/p4_oneway_experiment.md、classify(oneway_half=True)）: 一方通行の道は片方向だけなので、車道 6 m
# （両方向の道の片側分）あればよいとする。車線・ROW の根拠の閾値を両方向の半分にする。Papli の実測は走った側の
# 幅（その向きに使える幅）なので 6 m のまま。根拠の無い一方通行の細い道は広げない
ONEWAY_MIN_LANES = 2         # OSM の一方通行の lanes はその向きの車線数。2 × 3.5 m = 7 m
ONEWAY_PWD_MIN_LANES = 2
ONEWAY_PWD_MIN_ROW_M = 12.0
# 判定の直し（docs/p4_oneway_experiment.md の 6 節、classify(divided_pair_lanes=True)）: 中央分離帯のある道は OSM では
# 上り線・下り線の 2 本の一方通行で描かれ、lanes はそれぞれ片方向の車線数。そこに両方向用の MIN_LANES（4）を
# 当てていたのは誤りなので、分離帯の片側（divided_pairs）だけ ONEWAY_MIN_LANES（2）にする。PWD の ROW は道全体の
# 幅なので緩めない。分離帯の無い一方通行は今のまま
DIVIDED_MAX_M = 40.0         # 道の中点から逆向きの相手の線まで（デリーの分離帯つきの道の上下線の中心線の間は 10〜30 m）
DIVIDED_MIN_ANGLE = 150      # 相手の、いちばん近い所の向きとの差（度）。150〜210 度 = ほぼ逆向き
DIVIDED_END_M = 5.0          # 相手のいちばん近い所が相手の端から 5 m 以内なら、並んでいるのではなく交差・接続とみなす
ROUNDABOUT = {"roundabout", "circular", "turnaround"}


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


def _col(edges: pd.DataFrame, name: str, default) -> pd.Series:
    return edges[name] if name in edges else pd.Series(default, index=edges.index)


def pwd_ok(row_m, lanes, min_lanes=PWD_MIN_LANES, min_row_m=PWD_MIN_ROW_M) -> pd.Series:
    """PWD の台帳の値で片側 6 m を超えるか。車線があれば車線、無ければ ROW で決める。
    min_lanes / min_row_m は道ごとの配列でもよい（一方通行の実験で道ごとに閾値を変えるため）。"""
    row_m = pd.to_numeric(pd.Series(row_m), errors="coerce")
    lanes = pd.to_numeric(pd.Series(lanes), errors="coerce").where(lambda x: x > 0)
    by_lanes = lanes >= np.asarray(min_lanes, float)
    by_row = row_m >= np.asarray(min_row_m, float)
    return by_lanes.where(lanes.notna(), by_row).fillna(False).astype(bool)


def _only(h, classes: set) -> bool:
    """道の分類（リストのこともある）がすべて classes に入るか。"""
    hs = _as_list(h)
    return bool(hs) and all(x in classes for x in hs)


def _is_true(v) -> bool:
    """OSM の oneway（bool、'True' / 'False'、簡略化でまとめた道ではリスト）。すべて True のときだけ一方通行。"""
    xs = _as_list(v)
    return bool(xs) and all(x.strip().lower() in ("true", "yes", "1", "-1") for x in xs)


def _names(v) -> set[str]:
    return {x.strip().lower() for x in _as_list(v) if x.strip()}


def divided_pairs(edges, max_m: float = DIVIDED_MAX_M, min_angle: float = DIVIDED_MIN_ANGLE,
                  end_m: float = DIVIDED_END_M) -> np.ndarray:
    """中央分離帯のある道の片側（上り線・下り線の 1 本）とみなせる一方通行の道か。edges: geometry（メートルの座標）、
    oneway（任意で name, junction）。次をすべて満たす相手（別の一方通行の道）があれば True:
      - 道の中点から相手の線まで max_m 以内（上下線は並んで走る）
      - 相手のいちばん近い所での向きが、道の向きと min_angle 度以上ちがう（150〜210 度 = ほぼ逆向き）。相手全体の
        向きではなく近い所の向きを見るので、曲がった道・長い道でも比べられる
      - そのいちばん近い所が相手の端から end_m より内側（相手が道に突き当たる・つながるだけの交差は除く）
      - 名前が同じ（簡略化でまとめた道は名前のどれかが同じ）か、両方とも名前が無い。並行する別の通り
        （一方通行の対になった 2 本の通り・側道）を分離帯の上下線と取り違えないため
      - どちらもロータリー（junction = roundabout / circular / turnaround）ではない。小さなロータリーは向かい側が
        40 m 以内で逆向きになり、名前も同じか無いことが多いため"""
    import shapely
    n = len(edges)
    out = np.zeros(n, bool)
    ow = _col(edges, "oneway", False).map(_is_true).to_numpy(bool)
    rb = _col(edges, "junction", None).map(lambda j: any(x in ROUNDABOUT for x in _as_list(j))).to_numpy(bool)
    cand = np.flatnonzero(ow & ~rb)
    if len(cand) < 2:
        return out
    g = edges.geometry.to_numpy()[cand]
    names = _col(edges, "name", None).to_numpy()[cand]
    mid = shapely.line_interpolate_point(g, 0.5, normalized=True)
    a = shapely.line_interpolate_point(g, 0.45, normalized=True)
    b = shapely.line_interpolate_point(g, 0.55, normalized=True)
    ang = np.degrees(np.arctan2(shapely.get_y(b) - shapely.get_y(a), shapely.get_x(b) - shapely.get_x(a)))
    ei, pi = shapely.STRtree(g).query(mid, predicate="dwithin", distance=max_m)
    keep = ei != pi
    ei, pi = ei[keep], pi[keep]
    if len(ei) == 0:
        return out
    pl = g[pi]
    t = shapely.line_locate_point(pl, mid[ei])
    ln = shapely.length(pl)
    inside = (t > end_m) & (t < ln - end_m)
    pa = shapely.line_interpolate_point(pl, np.maximum(t - 5, 0))
    pb = shapely.line_interpolate_point(pl, np.minimum(t + 5, ln))
    ang_p = np.degrees(np.arctan2(shapely.get_y(pb) - shapely.get_y(pa), shapely.get_x(pb) - shapely.get_x(pa)))
    diff = np.abs((ang[ei] - ang_p + 180) % 360 - 180)
    ok = inside & (diff >= min_angle)
    nm = [_names(x) for x in names]
    same = np.array([(not nm[i] and not nm[j]) or bool(nm[i] & nm[j]) for i, j in zip(ei, pi, strict=True)], bool)
    hit = np.unique(ei[ok & same])
    out[cand[hit]] = True
    return out


def classify(edges: pd.DataFrame, strict: bool = True, oneway_half: bool = False,
             divided_pair_lanes: bool = False) -> pd.DataFrame:
    """道ごとの判定。edges: highway, lanes, papli_ft, papli_n, bus
    （任意で bus_gps, bus_gps_vehicles, pwd_row_m, pwd_lanes, oneway）。eligible と reason を足して返す。
    strict=False は衛星画像で確かめる前の規則（比べるため）。
    oneway_half=True（実験。既定はオフ）: 一方通行（oneway が True）の道だけ、車線・ROW の閾値を片方向分にする
    （OSM の車線 ONEWAY_MIN_LANES、PWD の車線 ONEWAY_PWD_MIN_LANES / ROW ONEWAY_PWD_MIN_ROW_M）。
    Papli の実測（走った側の幅）の閾値と、GPS_SKIP・PWD_MINOR・secondary の規則は変えない。
    divided_pair_lanes=True（判定の直し。既定はオフ）: 中央分離帯のある道の片側（divided_pair 列が True の一方通行。
    divided_pairs で作る）だけ、OSM の車線の閾値を ONEWAY_MIN_LANES にする（OSM の一方通行の lanes は片方向の数）。
    PWD・Papli の閾値は変えない。"""
    hw = edges.highway
    measured = edges.papli_n.fillna(0) >= MIN_PAPLI_POINTS
    oneway = (_col(edges, "oneway", False).map(_is_true).to_numpy(bool) if oneway_half
              else np.zeros(len(edges), bool))
    half_lanes = oneway.copy()
    if divided_pair_lanes:
        half_lanes |= (_col(edges, "oneway", False).map(_is_true).to_numpy(bool)
                       & _col(edges, "divided_pair", False).fillna(False).astype(bool).to_numpy())
    lanes = edges.lanes.map(_max_lanes).to_numpy() >= np.where(half_lanes, ONEWAY_MIN_LANES, MIN_LANES)
    bus = _col(edges, "bus", False).fillna(False).astype(bool)
    gps = _col(edges, "bus_gps", False).fillna(False).astype(bool)
    pwd_row = _col(edges, "pwd_row_m", np.nan)
    pwd_lanes = _col(edges, "pwd_lanes", np.nan)
    skip = hw.map(lambda h: _only(h, PWD_SKIP))
    ok_pwd = pwd_ok(pwd_row.to_numpy(), pwd_lanes.to_numpy(),
                    np.where(oneway, ONEWAY_PWD_MIN_LANES, PWD_MIN_LANES),
                    np.where(oneway, ONEWAY_PWD_MIN_ROW_M, PWD_MIN_ROW_M)).to_numpy()
    major = hw.map(lambda h: any(x in MAJOR for x in _as_list(h)))
    if strict:
        gps = gps & ~hw.map(lambda h: _only(h, GPS_SKIP))
        minor = hw.map(lambda h: _only(h, PWD_MINOR)).to_numpy()
        row = pd.to_numeric(pwd_row, errors="coerce").to_numpy()
        strong = (row >= PWD_MINOR_ROW_M) & (pd.to_numeric(pwd_lanes, errors="coerce").to_numpy() >= PWD_MINOR_LANES)
        ok_pwd = ok_pwd & (~minor | strong)
        seen = _col(edges, "bus_gps_vehicles", 0).fillna(0).to_numpy() >= 1
        secondary_only = hw.map(lambda h: _only(h, SECONDARY)).to_numpy()
        major = major & ~(secondary_only & ~seen)
    # PWD は「広い」ときだけ使う。PWD で狭い道は OSM に任せる（衛星画像で見ると、PWD で狭い幹線は半分以上が
    # 実際は広かった。車線数が片方向の数で入っているなど、台帳の値が粗いため）
    pwd = pd.to_numeric(pwd_row, errors="coerce").notna().to_numpy() & ~skip.to_numpy() & ok_pwd
    reason = np.select(
        [measured, bus, gps, pwd, major, lanes],
        ["measured", "bus_route", "bus_gps", "pwd", "osm_major", "osm_lanes"], default="osm_minor")
    eligible = np.where(measured, edges.papli_ft >= MIN_WIDTH_FT, reason != "osm_minor")
    return edges.assign(eligible=eligible.astype(bool), reason=reason)


def classify_legacy(edges: pd.DataFrame) -> pd.DataFrame:
    """前の判定（実測 → GTFS のバス路線 → OSM）。比べるために残す。"""
    return classify(edges.assign(bus_gps=False, pwd_row_m=np.nan, pwd_lanes=np.nan), strict=False)


def evaluate(e: pd.DataFrame) -> dict:
    """Papli の実測がある道を正解にして、実測を隠したときに各段・各判定がどれだけ当たるかを測る（長さで重み付け）。

    正解は「実測の中央値が片側 6 m 以上か」。PWD・GPS が無い列は無視する。"""
    m = e[e.papli_n.fillna(0) >= MIN_PAPLI_POINTS].copy()
    truth = (m.papli_ft >= MIN_WIDTH_FT).to_numpy()
    w = m.length.to_numpy() if "length" in m else np.ones(len(m))
    hidden = m.assign(papli_n=0)

    def score(pred, mask=None) -> dict:
        mask = np.ones(len(m), bool) if mask is None else np.asarray(mask, bool)
        if not mask.any():
            return {"km": 0.0}
        t, p, ww = truth[mask], np.asarray(pred, bool)[mask], w[mask]
        tp, fp = ww[t & p].sum(), ww[~t & p].sum()
        fn, tn = ww[t & ~p].sum(), ww[~t & ~p].sum()
        return {"km": round(float(ww.sum() / 1000), 1),
                "accuracy_%": round(float((tp + tn) / ww.sum() * 100), 1),
                "precision_%": round(float(tp / (tp + fp) * 100), 1) if tp + fp else None,   # 可とした道のうち本当に広い
                "recall_%": round(float(tp / (tp + fn) * 100), 1) if tp + fn else None,      # 広い道のうち可とした
                "false_ok_%": round(float(fp / (fp + tn) * 100), 1) if fp + tn else None,    # 狭い道のうち可とした
                "wide_share_%": round(float(ww[t].sum() / ww.sum() * 100), 1)}

    new = classify(hidden)
    old = classify_legacy(hidden)
    out = {"measured_edges": len(m), "measured_km": round(float(w.sum() / 1000), 1),
           "measured_wide_%": round(float(w[truth].sum() / w.sum() * 100), 1),
           "all_new": score(new.eligible), "all_legacy": score(old.eligible), "by_reason_new": {}, "by_source": {}}
    for r in ["bus_route", "bus_gps", "pwd", "osm_major", "osm_lanes", "osm_minor"]:
        mask = (new.reason == r).to_numpy()
        if mask.any():
            out["by_reason_new"][r] = score(new.eligible, mask)
    # 段の順番に関係なく、その根拠だけで決めたら当たるか（その根拠がある道だけ）
    srcs = {"bus_route": (_col(m, "bus", False).fillna(False).astype(bool), True),
            "bus_gps": (_col(m, "bus_gps", False).fillna(False).astype(bool), True),
            "osm_major_or_lanes": (classify(hidden.assign(bus=False, bus_gps=False, pwd_row_m=np.nan)).reason
                                   .isin(["osm_major", "osm_lanes"]), True)}
    for name, (mask, _) in srcs.items():
        mask = mask.to_numpy()
        if mask.any():
            out["by_source"][name] = score(np.ones(len(m), bool), mask)
    if "pwd_row_m" in m:
        skip = m.highway.map(lambda h: bool(_as_list(h)) and all(x in PWD_SKIP for x in _as_list(h))).to_numpy()
        has = pd.to_numeric(m.pwd_row_m, errors="coerce").notna().to_numpy() & ~skip
        if has.any():
            out["by_source"]["pwd"] = score(pwd_ok(m.pwd_row_m.to_numpy(), m.pwd_lanes.to_numpy()).to_numpy(), has)
            sweep = {}
            for th in [18, 20, 22, 24, 26, 28, 30]:
                p = (pd.to_numeric(m.pwd_row_m, errors="coerce") >= th).to_numpy()
                sweep[f"row>={th}"] = score(p, has)
            for ln in [2, 3, 4, 6]:
                p = (pd.to_numeric(m.pwd_lanes, errors="coerce") >= ln).to_numpy()
                sweep[f"lanes>={ln}"] = score(p, has & pd.to_numeric(m.pwd_lanes, errors="coerce").gt(0).to_numpy())
            out["pwd_threshold_sweep"] = sweep
    return out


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


def pwd_per_edge(edges, pwd, max_dist_m: float = PWD_MAX_DIST_M, max_angle: float = PWD_MAX_ANGLE) -> pd.DataFrame:
    """OSM の道（UTM の GeoDataFrame）ごとに、近くて向きのそろった PWD の線の ROW と車線を当てる。
    道の中点から max_dist_m 以内で、向きの差が max_angle 度以内の PWD の線のうち最も近いもの。"""
    import shapely
    res = pd.DataFrame({"pwd_row_m": np.nan, "pwd_lanes": np.nan}, index=edges.index)
    if pwd is None or len(pwd) == 0:
        return res
    tree = shapely.STRtree(pwd.geometry.values)
    geoms = edges.geometry.values
    mid = shapely.line_interpolate_point(geoms, 0.5, normalized=True)
    a = shapely.line_interpolate_point(geoms, 0.4, normalized=True)
    b = shapely.line_interpolate_point(geoms, 0.6, normalized=True)
    ei, pi = tree.query(mid, predicate="dwithin", distance=max_dist_m)
    if len(ei) == 0:
        return res
    d = shapely.distance(mid[ei], pwd.geometry.values[pi])
    # PWD の線の、中点に一番近い所の向き
    pl = pwd.geometry.values[pi]
    t = shapely.line_locate_point(pl, mid[ei])
    pa = shapely.line_interpolate_point(pl, np.maximum(t - 5, 0))
    pb = shapely.line_interpolate_point(pl, t + 5)
    ang_e = np.degrees(np.arctan2(shapely.get_y(b[ei]) - shapely.get_y(a[ei]), shapely.get_x(b[ei]) - shapely.get_x(a[ei])))
    ang_p = np.degrees(np.arctan2(shapely.get_y(pb) - shapely.get_y(pa), shapely.get_x(pb) - shapely.get_x(pa)))
    diff = np.abs((ang_e - ang_p + 90) % 180 - 90)            # 向き（上り下り）は問わない
    ok = diff <= max_angle
    c = pd.DataFrame({"e": ei[ok], "p": pi[ok], "d": d[ok]}).sort_values("d").drop_duplicates("e")
    res.iloc[c.e.to_numpy(), 0] = pwd.row_m.to_numpy()[c.p.to_numpy()]
    res.iloc[c.e.to_numpy(), 1] = pd.to_numeric(pwd.lanes, errors="coerce").to_numpy()[c.p.to_numpy()]
    return res


def gps_vehicles_per_edge(G, gps_dir=GPS, days: int = 3, every: int = GPS_SAMPLE_EVERY,
                          max_dist_m: float = GPS_MAX_DIST_M) -> pd.Series:
    """バスの GPS の点を近い道に当て、道ごとに何台のバスが通ったかを数える（走っている点だけ、speed > 5）。
    GPS は 10 m 前後ずれるので、並行する側道に当たらないよう max_dist_m を小さめにする。"""
    import duckdb
    import geopandas as gpd
    import osmnx as ox
    files = sorted(gps_dir.glob("date=*/part.parquet"))[:days]
    if not files:
        return pd.Series(dtype=int)
    con = duckdb.connect()
    q = f"""SELECT vehicle_id, lat, lng FROM (
              SELECT vehicle_id, lat, lng, speed, row_number() OVER () AS rn
              FROM read_parquet({[str(f) for f in files]})) WHERE speed > 5 AND rn % {every} = 0"""
    pts = con.execute(q).df()
    g = gpd.GeoDataFrame(pts, geometry=gpd.points_from_xy(pts.lng, pts.lat), crs="EPSG:4326").to_crs(UTM)
    edges, dist = ox.distance.nearest_edges(G, g.geometry.x.to_numpy(), g.geometry.y.to_numpy(), return_dist=True)
    df = pd.DataFrame({"edge": [tuple(x) for x in edges], "veh": pts.vehicle_id, "d": dist})
    df = df[df.d <= max_dist_m]
    return df.groupby("edge").veh.nunique()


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
    from . import p4_pwd
    pwd = p4_pwd.load()
    if pwd is not None:
        e = e.join(pwd_per_edge(e, pwd.to_crs(UTM)))
    veh = gps_vehicles_per_edge(G)
    e["bus_gps_vehicles"] = [veh.get((u, v, k), 0) for u, v, k in zip(e.u, e.v, e.key, strict=True)]
    e["bus_gps"] = e.bus_gps_vehicles >= GPS_MIN_VEHICLES
    e = classify(e.assign(lanes=e.get("lanes", np.nan)))
    km = e.groupby("reason").length.sum() / 1000
    ok_km = e[e.eligible].groupby("reason").length.sum() / 1000
    summary = {
        "edges": len(e), "km_total": round(float(e.length.sum() / 1000)),
        "km_by_reason": {k: round(float(v)) for k, v in km.items()},
        "km_eligible_by_reason": {k: round(float(v)) for k, v in ok_km.items()},
        "km_eligible": round(float(e[e.eligible].length.sum() / 1000)),
        "papli_points_used": int(pe.papli_n.sum()), "papli_edges": int((pe.papli_n >= MIN_PAPLI_POINTS).sum()),
        "measured_edges_wide_%": round(float((e[e.reason == "measured"].papli_ft >= MIN_WIDTH_FT).mean() * 100), 1),
    }
    # 実測と OSM の分類の答え合わせ: 実測のある道で、OSM の分類だけで決めたら当たったか
    m = e[e.reason == "measured"].copy()
    m_osm = classify(m.assign(papli_n=0, bus=False, bus_gps=False, pwd_row_m=np.nan))
    agree = (m_osm.eligible == m.eligible)
    summary["osm_rule_vs_measured_agree_%"] = round(float(agree.mean() * 100), 1)
    summary["osm_rule_false_ok_%"] = round(float(((m_osm.eligible) & (~m.eligible)).mean() * 100), 1)
    summary["eval"] = evaluate(e)
    summary["km_eligible_legacy"] = round(float(e[classify_legacy(e).eligible].length.sum() / 1000))
    loose = classify(e, strict=False).eligible
    summary["km_eligible_before_satellite_check"] = round(float(e[loose].length.sum() / 1000))
    return e, summary


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    e, summary = build()
    print(json.dumps(summary, ensure_ascii=False, indent=1), flush=True)
    OUT.mkdir(parents=True, exist_ok=True)
    RESULTS.mkdir(parents=True, exist_ok=True)
    (RESULTS / "roads_summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=1), encoding="utf-8")
    cols = ["u", "v", "key", "length", "highway", "lanes", "papli_ft", "papli_n", "bus", "bus_gps", "bus_gps_vehicles",
            "pwd_row_m", "pwd_lanes", "eligible", "reason", "geometry"]
    out = e[[c for c in cols if c in e]].copy()
    # OSM の簡略化した道はタグがリストになるので、文字列にしてから保存する
    for c in ("highway", "lanes"):
        if c in out:
            out[c] = out[c].map(lambda v: None if v is None or (isinstance(v, float) and np.isnan(v)) else str(v))
    out.to_parquet(OUT / "roads.parquet", index=False)


if __name__ == "__main__":
    main()
