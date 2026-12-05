"""問題4: 路線が実際に通る道の GPS の速さで、路線ごと・時間ごとの所要時間を出す（Strategy.route_speed）。

前の版（tsh.p4_speed.local_speed）は、駅から 3.5 km 以内のバスの区間の平均の速さを路線長に掛けていたので、
幹線を走る路線も細い道を走る路線も同じ速さになっていた。ここでは:

1. 道の網（OSM の辺。u → v の向きつき）の辺ごとに、近くて向きの合う GPS 区間（バス停 → バス停。
   data/processed_v2/all/link_hour.parquet）を当てる。区間は始点・終点のバス停を結ぶ線分とみなし、
   辺の中点が線分から MATCH_M 以内・線分の範囲内、向きの差が MAX_ANGLE 以内のもの。区間の道のり（link_m）が
   線分の長さの MAX_LINK_DETOUR 倍を超える区間（曲がった道。線分が道から外れる）は使わない。
2. 辺の時間 h の速さ = 当たった区間の Σ 長さ / Σ 秒（長さで重みをつけた調和平均）。外れ値対策:
   - 速さを V_MIN〜V_MAX km/h に収める（停車込みのバスの速さ。5 km/h 未満は終点での待ちや当て違い、
     60 km/h 超は市内の停車ありのバスではありえない）
   - 件数の少ない辺は、駅まわりの速さ（local_speed）と「1 km あたりの時間」で混ぜる:
     (n × GPS + N_PRIOR × 駅まわり) / (n + N_PRIOR)。n = 当たった区間の観測の数
   - 当たらない辺（今バスの走らない道など）は駅まわりの速さで代用する
3. 路線の時間 h の走る時間 = Σ 辺の長さ / 辺の速さ(h)（1 km あたりの時間を足すので調和平均の形）。

向き（Strategy.speed_direction）: True なら向きの差を 0〜180 度で測り、同じ向きの区間だけを当てる
（往復の行き＝駅から離れる向きと、帰り＝駅へ向かう向きで別の速さ）。False なら道の軸が合えば両方の向きの区間を
混ぜる（0〜90 度で測る）。

日によるばらつき（Strategy.speed_p85）: 区間 × 日 × 時の中央値（tsh.p4_link_days）から、路線ごとに日ごとの
「遅さの比」ρ_d(h) = Σ その日に観測のある辺の 長さ × 1 km あたりの時間 / 同じ辺の中央値での値 を作り、
路線の 85% の時間 = 中央値の時間 × q85(ρ) / q50(ρ)。辺ごとの 85% を足すと（辺どうしは完全には連動しないので）
過大になるため、路線の中で同じ日の値を足してから日の間で 85% をとる。観測の無い辺は、その日の ρ に従う
（同じ路線の中では完全に連動すると仮定）。GPS の当たらない路線は、駅まわりの区間で同じ比を作る。
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import pandas as pd
from scipy import sparse
from scipy.spatial import cKDTree

from . import common as C

MATCH_M = 30.0
MAX_ANGLE = 30.0
MAX_LINK_DETOUR = 1.3
MIN_CHORD_M = 50.0
SAMPLE_M = 10.0
V_MIN, V_MAX = 5.0, 60.0
N_PRIOR = 20.0
Q_SLOW = 0.85
DAY_MIN_SHARE = 0.3     # その日に観測のある辺が、当たった辺の長さの 30% 以上ある日だけ使う
MIN_DAYS = 5
HOURS = np.arange(24)


# ---------- 純粋関数 ----------

def bearing_deg(dx, dy) -> np.ndarray:
    """向き（度、東 = 0、反時計回り、0〜360）。"""
    return np.degrees(np.arctan2(dy, dx)) % 360


def angle_diff(a, b, directed: bool = True) -> np.ndarray:
    """向きの差（度）。directed=True: 0〜180（逆向きは 180）、False: 道の軸の差 0〜90（逆向きは 0）。"""
    d = np.abs((np.asarray(a) - np.asarray(b) + 180) % 360 - 180)
    return d if directed else np.minimum(d, 180 - d)


def seg_dist(px, py, ax, ay, bx, by) -> tuple[np.ndarray, np.ndarray]:
    """点から線分 a-b への距離と、線分上の位置 t（0 = a、1 = b。範囲外もそのまま返す）。"""
    dx, dy = bx - ax, by - ay
    l2 = np.maximum(dx * dx + dy * dy, 1e-9)
    t = ((px - ax) * dx + (py - ay) * dy) / l2
    tc = np.clip(t, 0, 1)
    return np.hypot(px - (ax + tc * dx), py - (ay + tc * dy)), t


def pace_from(num_m, den_s) -> np.ndarray:
    """Σ 長さ・Σ 秒 → 1 m あたりの秒（V_MIN〜V_MAX km/h に収める）。長さが 0 なら NaN。"""
    num = np.asarray(num_m, float)
    den = np.asarray(den_s, float)
    with np.errstate(divide="ignore", invalid="ignore"):
        p = np.where(num > 0, den / num, np.nan)
    return np.clip(p, 3.6 / V_MAX, 3.6 / V_MIN)


def blend_pace(pace_gps, n, pace_local, n_prior: float = N_PRIOR) -> np.ndarray:
    """GPS の 1 m あたりの秒と、駅まわりの値を件数で混ぜる。GPS が無い（NaN）ところは駅まわりの値。"""
    g = np.asarray(pace_gps, float)
    n = np.where(np.isnan(g), 0.0, np.asarray(n, float))
    loc = np.broadcast_to(np.asarray(pace_local, float), g.shape)
    return (n * np.nan_to_num(g) + n_prior * loc) / (n + n_prior)


def run_minutes(lengths_m, pace) -> np.ndarray:
    """辺の長さ（E）と 1 m あたりの秒（E × H）→ 時間ごとの走る時間（分）。"""
    return (np.asarray(lengths_m, float)[:, None] * np.asarray(pace, float)).sum(axis=0) / 60


def slow_ratio(rho: np.ndarray, q: float = Q_SLOW, min_days: int = MIN_DAYS) -> np.ndarray:
    """日ごとの遅さの比（D × H、無い日は NaN）→ 時間ごとの q 分位 / 中央値（1 未満は 1）。日が少なければ NaN。"""
    r = np.asarray(rho, float)
    ok = (~np.isnan(r)).sum(axis=0) >= min_days
    with np.errstate(all="ignore"):
        import warnings
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", RuntimeWarning)
            out = np.nanquantile(r, q, axis=0) / np.nanquantile(r, 0.5, axis=0)
    return np.where(ok, np.maximum(out, 1.0), np.nan)


def day_ratio(lengths_m, pace_day, pace_med, min_share: float = DAY_MIN_SHARE) -> np.ndarray:
    """日ごとの遅さの比 ρ_d(h)（D × H）。pace_day: E × D × H（無いところ NaN）、pace_med: E × H。
    その日に観測のある辺だけで Σ 長さ × 1 m あたりの秒 を中央値のときと比べる。観測のある辺の長さが
    全体の min_share 未満の日は NaN。"""
    L = np.asarray(lengths_m, float)[:, None, None]
    pd_ = np.asarray(pace_day, float)
    pm = np.asarray(pace_med, float)[:, None, :]
    have = ~np.isnan(pd_) & ~np.isnan(pm)
    num = (L * np.where(have, pd_, 0)).sum(axis=0)
    den = (L * np.where(have, pm, 0)).sum(axis=0)
    share = (L * have).sum(axis=0) / max(float(L.sum()), 1e-9)
    with np.errstate(divide="ignore", invalid="ignore"):
        r = num / den
    return np.where((share >= min_share) & (den > 0), r, np.nan)


# ---------- GPS 区間と道の辺の対応 ----------

def match_edges(exy: np.ndarray, lxy: np.ndarray, match_m: float = MATCH_M,
                max_angle: float = MAX_ANGLE) -> pd.DataFrame:
    """辺（E × [x0, y0, x1, y1]）と区間（L × [ax, ay, bx, by]）の対応。返り値: edge, link, same_dir
    （道の軸が合うもの。same_dir = 向きも合う）。辺の中点が区間の線分から match_m 以内で、線分の範囲内。"""
    mx, my = (exy[:, 0] + exy[:, 2]) / 2, (exy[:, 1] + exy[:, 3]) / 2
    seg = np.hypot(lxy[:, 2] - lxy[:, 0], lxy[:, 3] - lxy[:, 1])
    k = np.maximum(np.ceil(seg / SAMPLE_M).astype(int), 1)
    lid = np.repeat(np.arange(len(lxy)), k + 1)
    t = np.concatenate([np.linspace(0, 1, kk + 1) for kk in k])
    px = lxy[lid, 0] + t * (lxy[lid, 2] - lxy[lid, 0])
    py = lxy[lid, 1] + t * (lxy[lid, 3] - lxy[lid, 1])
    hits = cKDTree(np.c_[px, py]).query_ball_point(np.c_[mx, my], r=match_m + SAMPLE_M)
    ei = np.repeat(np.arange(len(exy)), [len(h) for h in hits])
    li = lid[np.concatenate([np.asarray(h, int) for h in hits])] if len(ei) else np.array([], int)
    pairs = pd.DataFrame({"edge": ei, "link": li}).drop_duplicates()
    e, j = pairs.edge.to_numpy(), pairs.link.to_numpy()
    d, tt = seg_dist(mx[e], my[e], lxy[j, 0], lxy[j, 1], lxy[j, 2], lxy[j, 3])
    be = bearing_deg(exy[e, 2] - exy[e, 0], exy[e, 3] - exy[e, 1])
    bl = bearing_deg(lxy[j, 2] - lxy[j, 0], lxy[j, 3] - lxy[j, 1])
    ok = (d <= match_m) & (tt >= 0) & (tt <= 1) & (angle_diff(be, bl, directed=False) <= max_angle)
    same = angle_diff(be, bl, directed=True) <= max_angle
    return pd.DataFrame({"edge": e[ok], "link": j[ok], "same_dir": same[ok]}).reset_index(drop=True)


def load_link_table(lh: pd.DataFrame | None = None) -> tuple[pd.DataFrame, pd.DataFrame]:
    """平日の区間（UTM の始点・終点、道のり）と、区間 × 時の中央値の秒・件数。曲がった区間は外す。"""
    from . import p4_data as DATA
    from . import p4_speed as V
    if lh is None:
        lh = pd.read_parquet(V.LINK_HOUR)
    lh = lh[(lh.day_type == "weekday") & lh.link_m.notna() & (lh.sec > 0)]
    lh = lh.astype({"from_stop": str, "to_stop": str})
    links = lh.groupby(["from_stop", "to_stop"], as_index=False).link_m.first()
    s = C.stops()[["stop_id", "stop_lat", "stop_lon"]]
    links = links.merge(s.rename(columns={"stop_id": "from_stop", "stop_lat": "la", "stop_lon": "oa"}), on="from_stop")
    links = links.merge(s.rename(columns={"stop_id": "to_stop", "stop_lat": "lb", "stop_lon": "ob"}), on="to_stop")
    a = DATA.to_utm(links.oa.to_numpy(), links.la.to_numpy())
    b = DATA.to_utm(links.ob.to_numpy(), links.lb.to_numpy())
    links = links.assign(ax=a[:, 0], ay=a[:, 1], bx=b[:, 0], by=b[:, 1])
    chord = np.hypot(links.bx - links.ax, links.by - links.ay)
    links = links[(chord >= MIN_CHORD_M) & (links.link_m <= MAX_LINK_DETOUR * chord)].reset_index(drop=True)
    links["link"] = np.arange(len(links))
    hourly = lh.merge(links[["from_stop", "to_stop", "link"]], on=["from_stop", "to_stop"])
    return links, hourly[["link", "hr", "sec", "n"]]


@dataclass
class SpeedModel:
    """辺 × 時の GPS の速さ（向きを分ける版・分けない版）と、日ごとの値（使うときに作る）。"""
    index: dict                     # (u, v) → 辺の番号
    links: pd.DataFrame
    a_dir: sparse.csr_matrix        # 辺 × 区間（向きも合う）
    a_any: sparse.csr_matrix        # 辺 × 区間（道の軸が合う。両方の向き）
    pace: dict                      # directed(bool) → (1 m あたりの秒 E × 24（当たらない・無い時は NaN）, 件数 E × 24)
    day: dict = field(default_factory=dict)   # directed → 1 m あたりの秒 E × D × 24（当てた辺だけ。使うとき作る）

    def mat(self, directed: bool) -> sparse.csr_matrix:
        return self.a_dir if directed else self.a_any


def _hour_matrix(hourly: pd.DataFrame, n_links: int, col: str) -> sparse.csr_matrix:
    return sparse.csr_matrix((hourly[col].to_numpy(float), (hourly.link.to_numpy(), hourly.hr.to_numpy())),
                             shape=(n_links, 24))


def build_model(g, xy: dict, lh: pd.DataFrame | None = None) -> SpeedModel:
    """道の網 g（向きつき）の辺に GPS 区間を当て、辺 × 時の 1 m あたりの秒を作る。"""
    links, hourly = load_link_table(lh)
    edges = list(g.edges())
    index = {e: i for i, e in enumerate(edges)}
    exy = np.array([[*xy[u], *xy[v]] for u, v in edges], float)
    lxy = links[["ax", "ay", "bx", "by"]].to_numpy()
    m = match_edges(exy, lxy)
    shape = (len(edges), len(links))
    a_any = sparse.csr_matrix((np.ones(len(m)), (m.edge, m.link)), shape=shape)
    md = m[m.same_dir]
    a_dir = sparse.csr_matrix((np.ones(len(md)), (md.edge, md.link)), shape=shape)
    lm = links.link_m.to_numpy()[hourly.link.to_numpy()]
    num_l = _hour_matrix(hourly.assign(m=lm), len(links), "m")
    den_l = _hour_matrix(hourly, len(links), "sec")
    n_l = _hour_matrix(hourly, len(links), "n")
    pace = {}
    for directed, a in ((True, a_dir), (False, a_any)):
        num, den, n = (np.asarray((a @ x).todense()) for x in (num_l, den_l, n_l))
        pace[directed] = (pace_from(num, den), n)
    return SpeedModel(index, links, a_dir, a_any, pace)


def _link_day(model: SpeedModel, ldh: pd.DataFrame) -> dict:
    """区間 × (日・時) の Σ 長さ・Σ 秒（疎行列）。1 回だけ作って持つ。"""
    if "links" in model.day:
        return model.day["links"]
    key = model.links.set_index(["from_stop", "to_stop"]).link
    ldh = ldh.astype({"from_stop": str, "to_stop": str})
    j = key.reindex(pd.MultiIndex.from_arrays([ldh.from_stop, ldh.to_stop])).to_numpy()
    ok = ~np.isnan(j)
    ldh, j = ldh[ok], j[ok].astype(int)
    days = np.sort(ldh.date.unique())
    col = np.searchsorted(days, ldh.date.to_numpy()) * 24 + ldh.hr.to_numpy().astype(int)
    shape = (len(model.links), len(days) * 24)
    num = sparse.csr_matrix((model.links.link_m.to_numpy()[j], (j, col)), shape=shape)
    den = sparse.csr_matrix((ldh.sec.to_numpy(float), (j, col)), shape=shape)
    model.day["links"] = {"num": num, "den": den, "n_days": len(days)}
    return model.day["links"]


def day_pace(model: SpeedModel, directed: bool, ldh: pd.DataFrame) -> dict:
    """当たった辺 × 日 × 時の 1 m あたりの秒（観測の無い日は NaN。float32）。rows: 辺の番号 → 行。"""
    if directed in model.day:
        return model.day[directed]
    ld = _link_day(model, ldh)
    a = model.mat(directed)
    rows = np.flatnonzero(np.asarray(a.sum(axis=1)).ravel() > 0)
    num = np.asarray((a[rows] @ ld["num"]).todense(), np.float32)
    den = np.asarray((a[rows] @ ld["den"]).todense(), np.float32)
    p = pace_from(num, den).astype(np.float32).reshape(len(rows), ld["n_days"], 24)
    model.day[directed] = {"rows": {int(r): k for k, r in enumerate(rows)}, "pace": p}
    return model.day[directed]


def local_slow_ratio(model: SpeedModel, ldh: pd.DataFrame, x: float, y: float,
                     radius_m: float = 3500.0) -> np.ndarray:
    """駅まわり（区間の中点が radius_m 以内）の区間で作った、時間ごとの 85% / 中央値（GPS の当たらない路線用）。"""
    ld = _link_day(model, ldh)
    lk = model.links
    near = np.flatnonzero(np.hypot((lk.ax + lk.bx) / 2 - x, (lk.ay + lk.by) / 2 - y) <= radius_m)
    if not len(near):
        return np.full(24, np.nan)
    nd = ld["n_days"]
    pd_ = pace_from(ld["num"][near].toarray(), ld["den"][near].toarray()).reshape(len(near), nd, 24)
    with np.errstate(all="ignore"):
        import warnings
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", RuntimeWarning)
            med = np.nanmedian(pd_, axis=1)
    return slow_ratio(day_ratio(lk.link_m.to_numpy()[near], pd_, med))


def edge_ids(model: SpeedModel, pairs: list, directed: bool) -> np.ndarray:
    """路線の辺（通る向きの (a, b)）→ 辺の番号（無ければ -1）。向きを分けないときは逆向きの辺でもよい。"""
    out = []
    for a, b in pairs:
        k = model.index.get((a, b), -1)
        if k < 0 and not directed:
            k = model.index.get((b, a), -1)
        out.append(k)
    return np.array(out, int)


def route_time(model: SpeedModel, pairs: list, lengths, local_pace, directed: bool,
               ldh: pd.DataFrame | None = None, local_ratio=None, with_indep: bool = False) -> dict:
    """路線（辺の列）の時間ごとの走る時間（分、中央値）・GPS の当たった長さの割合、
    ldh があれば 85% / 中央値の比 slow（日ごとの路線の時間から）。with_indep なら indep（辺ごとの 85% を
    足した場合。比べる用。辺ごとに分位をとるので遅い）も。
    local_pace: 駅まわりの 1 m あたりの秒（24）。local_ratio: 駅まわりの 85% / 中央値（24）。"""
    L = np.asarray(lengths, float)
    ids = edge_ids(model, pairs, directed)
    gp, gn = model.pace[directed]
    hit = ids >= 0
    gps = np.full((len(ids), 24), np.nan)
    n = np.zeros((len(ids), 24))
    gps[hit], n[hit] = gp[ids[hit]], gn[ids[hit]]
    pace = blend_pace(gps, n, np.asarray(local_pace, float)[None, :])
    out = {"run_min": run_minutes(L, pace),
           "gps_share": (L[:, None] * ~np.isnan(gps)).sum(axis=0) / max(float(L.sum()), 1e-9)}
    if ldh is None:
        return out
    loc = np.ones(24) if local_ratio is None else np.where(np.isnan(local_ratio), 1.0, local_ratio)
    dp = day_pace(model, directed, ldh)
    sel = [i for i, k in enumerate(ids) if k in dp["rows"]]
    if not sel:
        out["slow"] = loc
        if with_indep:
            out["indep"] = loc
        return out
    pdays = dp["pace"][[dp["rows"][int(ids[i])] for i in sel]].astype(float)
    r = slow_ratio(day_ratio(L[sel], pdays, gps[sel]))
    out["slow"] = np.where(np.isnan(r), loc, r)
    if not with_indep:
        return out
    er = np.ones_like(pace) * loc[None, :]
    e = _edge_ratio(pdays)
    er[sel] = np.where(np.isnan(e), loc[None, :], e)
    out["indep"] = run_minutes(L, pace * er) / np.maximum(out["run_min"], 1e-9)
    return out


def _edge_ratio(pdays: np.ndarray) -> np.ndarray:
    """辺ごとの 85% / 中央値（辺 × 時）。pdays: 辺 × 日 × 時。"""
    return np.stack([slow_ratio(pdays[i]) for i in range(len(pdays))]) if len(pdays) else np.zeros((0, 24))
