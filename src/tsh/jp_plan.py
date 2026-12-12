"""日本版（横浜市）駅フィーダー EV バス: 路線の候補 → 制約の確認 → 整数計画で台数ごとの路線網（v1）。

デリーの問題 4（tsh.p4_*）の手法を、日本のオープンデータに置き換えたもの。ルールはすべて Rules の引数。

  python -m tsh.jp_plan            → results/jp/ と docs/jp/data.js を作る（data/jp/ の材料が要る。tsh.jp_data download）

■ 流れ
1. 人: 250 m メッシュの人口を歩く道の節点に配り、既存のバス停からの道のり（平地 / 坂あり）を測る（tsh.jp_access）。
   「バスが遠い人」= 道のり > walk_m（300 m。比較に 400 m）。
2. 車の道: OSM の drive の網に、国土数値情報 N13 の幅員区分を空間結合（辺の 25/50/75% の点から 12 m 以内の
   最寄りの N13 の線の区分の多数決）。バスが通れる道 = 5.5 m 以上（N13 の区分 3〜5）。区分が不明・照合できない辺は、
   OSM の道路の種類が幹線（trunk/primary/secondary/tertiary）のときだけ通れるとする（「幅不明・幹線なので可」）。
   3〜5.5 m（区分 2）は「小型 EV なら可・現地確認要」として、別の版（small_ev）でだけ使う。高速道路（motorway）は使わない。
3. 候補: 駅ごとに、駅の最寄りの通れる節点から、片道 ≤ one_way_km の行き先（バスが遠い人の多い順に、間隔 ≥ 600 m で
   n_targets か所）への往復と、行き先 2 か所を回る循環（1 周 ≤ loop_km）。一方通行を守る（行きと帰りは別の最短経路）。
   新しいバス停を stop_spacing_m ごとに置き、そこから歩いて walk_m 以内の「バスが遠い人」をカバーする人とする。
4. 制約（全部の候補に計算し、表に出す）:
   - 既存の 1 系統との重なり ≤ max_overlap（両方向: 候補の道のりに占める割合と、系統の道のりに占める割合の大きい方）。
     系統の道 = N07 のバスルートの上の道のうち、P11 でその系統の停留所から 200 m 以内のもの（N07-22 は系統名を持たないため）。
   - 電池: 1 日の走行（車庫との往復を含む）で、使える電池（range_km × summer_factor）を割らないように、駅の折り返しで
     充電する時間（layover）を 5 分から延ばして決める。30 分でも足りない路線は外す。
   - 駅の充電器: 1 駅 max_chargers 基。路線ごとに同時に要る充電器 ⌈layover / headway⌉ 基の和 ≤ 4（整数計画の制約）。
   - 台数: 路線の台数 = ⌈1 周の分 / headway⌉。合計 ≤ 30 / 50 / 100 台。
5. 整数計画（tsh.p4_optimality と同じ定式化。scipy.optimize.milp = HiGHS）: 新しくカバーする人を最大化。
   主な案（300 m・平地）は 2 段目で、カバー ≥ 99.5% のまま「駅の乗降客数の平方根 × 路線の新カバー」の和を最大にする
   （乗降客数で重み付け。同じくらいカバーできるなら大きな駅に付ける）。最適性ギャップを必ず出す。
"""
from __future__ import annotations

import json
import math
import re
import sys
import time
from dataclasses import asdict, dataclass, field

import numpy as np
import pandas as pd
from scipy.optimize import Bounds, LinearConstraint, milp
from scipy.sparse import csr_matrix, hstack
from scipy.sparse.csgraph import dijkstra
from scipy.spatial import cKDTree

from . import jp_access as A
from . import jp_data as D
from .p4_optimality import Instance, aggregate_cells

RESULTS = D.ROOT / "results" / "jp"
DOCS = D.ROOT / "docs" / "jp"

# 道路の種類ごとの仮定の速さ（km/h。停留所での乗り降りと信号を含む平均。仮定であり実測ではない）
SPEED_KMH = {"trunk": 18.0, "primary": 17.0, "secondary": 16.0, "tertiary": 15.0,
             "unclassified": 13.0, "residential": 12.0, "living_street": 10.0, "service": 10.0}
SPEED_DEFAULT = 12.0
MAJOR = {"trunk", "primary", "secondary", "tertiary"}
DEPOT_WORDS = re.compile(r"営業所|車庫|操車場|出張所")


@dataclass(frozen=True)
class Rules:
    walk_m: float = 300.0            # バスが遠い人のしきい値（道のり）
    walk_m_compare: float = 400.0
    one_way_km: float = 5.0          # 往復の片道の上限
    loop_km: float = 10.0            # 循環の 1 周の上限
    min_width_class: int = 3         # N13 の幅員区分 3 = 5.5 m 以上
    small_ev_width_class: int = 2    # 3〜5.5 m（小型 EV なら可・現地確認要）
    max_overlap: float = 0.70
    fleets: tuple = (30, 50, 100)
    headway_min: float = 20.0        # 最低限の運行の間隔（分）
    layover_min: float = 5.0         # 駅の折り返しの最短（分。ここで充電）
    far_turn_min: float = 3.0        # 往復の先の折り返し（分）
    service_h: float = 16.0          # 運行時間（6〜22 時）
    charger_kw: float = 50.0         # 駅の急速充電器 1 基（CHAdeMO 50 kW を仮定）
    max_chargers: int = 4
    max_layover_min: float = 15.0    # 折り返しの充電の上限（v1 は 30 分。v2 は時刻表の計算と同じ 15 分）
    soc_floor: float = 0.20          # 電池の下限（SOC）
    battery_margin: float = 0.90     # 候補の見積もりでは、使える電池の 90% までに収める（1 台ずつの計算で足りなくならないように）
    depot_kmh: float = 20.0          # 車庫との回送の速さ（補機の時間に使う）
    depot_detour: float = 1.3
    stop_spacing_m: float = 300.0
    n_targets: int = 20
    target_spacing_m: float = 600.0
    min_target_m: float = 800.0
    n_loop_targets: int = 8
    station_snap_m: float = 400.0
    ilp_time_limit_s: float = 60.0
    second_stage_keep: float = 0.995


# ---------------------------------------------------------------- 車の道の網

@dataclass
class DriveNet:
    x: np.ndarray
    y: np.ndarray
    lon: np.ndarray
    lat: np.ndarray
    u: np.ndarray
    v: np.ndarray
    length: np.ndarray
    highway: np.ndarray
    width_class: np.ndarray     # 0 = 照合できない
    coords: list                # 辺ごとの経緯度の座標（道の形）
    oneway: np.ndarray
    bus_road: np.ndarray = field(default=None)
    systems: list = field(default=None)          # 辺ごとの既存系統の番号の集合

    @property
    def n(self) -> int:
        return len(self.x)

    def usable(self, rules: Rules, small_ev: bool) -> np.ndarray:
        wc = self.width_class
        ok = (wc >= rules.min_width_class) & (wc <= 5)
        unknown_major = ((wc == 0) | (wc == 6)) & np.isin(self.highway, list(MAJOR))
        ok = ok | unknown_major
        if small_ev:
            ok = ok | (wc == rules.small_ev_width_class)
        return ok & (self.highway != "motorway") & (self.highway != "motorway_link")

    def speed(self) -> np.ndarray:
        return np.array([SPEED_KMH.get(h.removesuffix("_link"), SPEED_DEFAULT) for h in self.highway])


def _first(v):
    return v[0] if isinstance(v, list) else v


def build_drive(G, n13) -> DriveNet:
    """OSM の drive の網を配列に。N13 の幅員区分を空間結合する。"""
    import osmnx as ox
    from shapely import STRtree, line_interpolate_point, linestrings
    Gp = ox.project_graph(G, to_crs=D.CRS_M)
    nodes = list(G.nodes)
    pos = {n: i for i, n in enumerate(nodes)}
    x = np.array([Gp.nodes[n]["x"] for n in nodes])
    y = np.array([Gp.nodes[n]["y"] for n in nodes])
    lon = np.array([G.nodes[n]["x"] for n in nodes])
    lat = np.array([G.nodes[n]["y"] for n in nodes])
    U, V, L, H, C, CM, O = [], [], [], [], [], [], []
    for a, b, k, d in G.edges(keys=True, data=True):
        dp = Gp.edges[a, b, k]           # 投影した網の辺は順番が同じとは限らないので、(a, b, k) で引く
        U.append(pos[a])
        V.append(pos[b])
        L.append(float(d.get("length", 0.0)))
        H.append(str(_first(d.get("highway", "unclassified"))))
        O.append(bool(d.get("oneway", False)))
        g = d.get("geometry")
        C.append([(round(p[0], 6), round(p[1], 6)) for p in g.coords] if g is not None
                 else [(round(lon[pos[a]], 6), round(lat[pos[a]], 6)), (round(lon[pos[b]], 6), round(lat[pos[b]], 6))])
        gp = dp.get("geometry")
        CM.append(np.asarray(gp.coords) if gp is not None else np.array([[x[pos[a]], y[pos[a]]], [x[pos[b]], y[pos[b]]]]))
    # N13 の幅員を結合: 辺の 25/50/75% の点から 12 m 以内の最寄りの N13 の線の区分の多数決
    n13m = n13.to_crs(D.CRS_M)
    n13m = n13m[n13m["road_type"].isin([1, 5])]          # 通常部（と不明）の道路だけ。徒歩道・庭園路・石段は除く
    tree = STRtree(n13m.geometry.values)
    wcls = n13m["width_class"].to_numpy()
    from shapely import LineString
    lines = np.array([LineString(c) for c in CM], dtype=object)
    samples = []
    for f in (0.25, 0.5, 0.75):
        samples.append(line_interpolate_point(lines, f, normalized=True))
    votes = np.zeros((len(U), 3), int)
    for j, pts in enumerate(samples):
        idx, dist = tree.query_nearest(pts, max_distance=12.0, return_distance=True, all_matches=False)
        got = np.zeros(len(U), int)
        got[idx[0]] = wcls[idx[1]]
        votes[:, j] = got
    wc = np.zeros(len(U), int)
    for i in range(len(U)):
        v = votes[i][votes[i] > 0]
        if len(v):
            vals, cnt = np.unique(v, return_counts=True)
            # 同数なら狭い方（安全側）
            wc[i] = int(vals[cnt == cnt.max()].min())
    return DriveNet(x, y, lon, lat, np.array(U), np.array(V), np.maximum(np.array(L), 0.1), np.array(H), wc, C,
                    np.array(O))


def build_drive_n13(n13) -> DriveNet:
    """OSM が取れないときの車の道: N13 の通常部の道路（高速道路を除く）。幅員は N13 そのもの（結合なし）。
    一方通行の情報が無いので、どの道も両向きに通れるとする（v1 の限界。docs/jp_method_ja.md に書く）。
    道路の種類: 国道 → primary、都道府県道 → secondary、市区町村道で 13 m 以上 → tertiary、それ以外 → residential。"""
    from pyproj import Transformer
    g = n13[(n13["road_type"] == 1) & (n13["category"] != 4)].reset_index(drop=True)
    gm = g.to_crs(D.CRS_M)
    first = np.array([ls.coords[0][:2] for ls in gm.geometry])
    last = np.array([ls.coords[-1][:2] for ls in gm.geometry])
    uniq, inv = np.unique(np.round(np.r_[first, last], 1), axis=0, return_inverse=True)
    inv = inv.ravel()
    a, b = inv[: len(g)], inv[len(g):]
    ok = a != b
    lon, lat = Transformer.from_crs(D.CRS_M, D.CRS_LL, always_xy=True).transform(uniq[:, 0], uniq[:, 1])
    cat, wc = g["category"].to_numpy(), g["width_class"].to_numpy()
    hw = np.where(cat == 1, "primary", np.where(cat == 2, "secondary",
                  np.where(wc >= 4, "tertiary", "residential")))
    ln = gm.geometry.length.to_numpy()
    coords = [[(round(p[0], 6), round(p[1], 6)) for p in ls.coords] for ls in g.geometry]
    idx = np.flatnonzero(ok)
    U = np.r_[a[idx], b[idx]]
    V = np.r_[b[idx], a[idx]]
    C = [coords[i] for i in idx] + [coords[i][::-1] for i in idx]
    return DriveNet(uniq[:, 0], uniq[:, 1], np.asarray(lon), np.asarray(lat), U, V,
                    np.maximum(np.r_[ln[idx], ln[idx]], 0.1), np.r_[hw[idx], hw[idx]], np.r_[wc[idx], wc[idx]], C,
                    np.zeros(len(U), bool))


def attach_existing_systems(net: DriveNet, n07, stops: pd.DataFrame, corridor_m: float = 200.0) -> dict:
    """既存の系統の道を辺に付ける。返り値: 系統の名前の表（番号 → 名前）。"""
    from shapely import STRtree, points
    n07m = n07.to_crs(D.CRS_M)
    mx = (net.x[net.u] + net.x[net.v]) / 2
    my = (net.y[net.u] + net.y[net.v]) / 2
    mid = points(mx, my)
    tree = STRtree(n07m.geometry.values)
    idx = tree.query(mid, predicate="dwithin", distance=25.0)
    bus = np.zeros(len(net.u), bool)
    bus[np.unique(idx[0])] = True
    net.bus_road = bus
    # 系統（事業者 | 系統名）→ 停留所の位置
    sx, sy = A.stops_xy(stops)
    keys, owner = {}, []
    for (op, routes) in zip(stops["operator"].fillna(""), stops["routes"].fillna(""), strict=True):
        ks = []
        for r in routes.split("|"):
            if r:
                ks.append(keys.setdefault(f"{op}｜{r}", len(keys)))
        owner.append(ks)
    t = cKDTree(np.c_[sx, sy])
    sysset = [set() for _ in range(len(net.u))]
    be = np.flatnonzero(bus)
    near = t.query_ball_point(np.c_[mx[be], my[be]], r=corridor_m)
    for e, lst in zip(be, near, strict=True):
        for s in lst:
            sysset[e].update(owner[s])
    net.systems = sysset
    return {v: k for k, v in keys.items()}


# ---------------------------------------------------------------- 候補

@dataclass
class Candidate:
    cid: int
    station: int
    kind: str                 # "往復" / "循環"
    edges: list               # 辺の番号の列（走る順）
    out_km: float
    back_km: float
    cycle_km: float
    run_min: float
    stop_nodes: np.ndarray    # 歩く網の節点の番号
    stop_ll: list
    far_node: int | None
    dead_end: bool
    narrow_m: float
    unknown_major_m: float
    overlap: float
    overlap_with: str
    layover_min: float = 0.0
    cycle_min: float = 0.0
    buses: int = 0
    chargers: int = 0
    daily_km_per_bus: float = 0.0
    battery_ok: bool = True
    deficit_kwh: float = 0.0
    depot_km: float = 0.0
    cover: dict = field(default_factory=dict)       # 版 → 歩く網の節点の番号（新しくカバーする人）
    drive_kwh: dict = field(default_factory=dict)   # 季節 → 1 周の走行の電力量（補機を除く。坂・回生込み）
    cycle_kwh: dict = field(default_factory=dict)   # 季節 → 1 周の電力量（補機込み）
    climb_m: float = 0.0
    depot_kwh: dict = field(default_factory=dict)   # 季節 → 1 日の車庫との回送の電力量
    riders: dict = field(default_factory=dict)      # (版, ケース) → tsh.jp_demand.route_riders の結果（単独）
    floor_buses: int = 0                            # 運行間隔の上限だけで決まる台数
    worst_season: str = ""
    usable_kwh: float = 0.0


def _path_edges(pred: np.ndarray, src: int, dst: int, emat: dict) -> list | None:
    if dst == src:
        return []
    out = []
    cur = dst
    while cur != src:
        p = pred[cur]
        if p < 0:
            return None
        out.append(emat[(p, cur)])
        cur = p
    return out[::-1]


def _edge_lookup(net: DriveNet, ok: np.ndarray) -> tuple[csr_matrix, dict]:
    """通れる辺だけの向きつきの行列と、(u, v) → 最短の辺の番号。"""
    df = pd.DataFrame({"u": net.u, "v": net.v, "l": net.length, "e": np.arange(len(net.u))})[ok]
    df = df.sort_values("l").drop_duplicates(["u", "v"])
    m = csr_matrix((df["l"].to_numpy(), (df["u"].to_numpy(), df["v"].to_numpy())), shape=(net.n, net.n))
    return m, dict(zip(zip(df["u"], df["v"], strict=True), df["e"], strict=True))


def _place_stops(net: DriveNet, edges: list, spacing: float) -> list[tuple[float, float, float]]:
    """道のりで spacing m ごとに停留所を置く（m の座標と、駅からの道のり m）。最初の点（駅）と折り返しも含む。"""
    pts = [(net.x[net.u[edges[0]]], net.y[net.u[edges[0]]], 0.0)]
    acc = 0.0
    cum = 0.0
    for e in edges:
        acc += net.length[e]
        cum += net.length[e]
        if acc >= spacing:
            pts.append((net.x[net.v[e]], net.y[net.v[e]], cum))
            acc = 0.0
    return pts


def generate(net: DriveNet, walk: A.WalkNet, st: pd.DataFrame, uncovered_w: np.ndarray, rules: Rules,
             small_ev: bool, sys_len: dict) -> tuple[list[Candidate], pd.DataFrame]:
    """駅ごとの候補。返り値: (候補, 駅ごとの候補づくりの記録)。"""
    ok = net.usable(rules, small_ev)
    m, emat = _edge_lookup(net, ok)
    mt = m.T.tocsr()
    has_edge = np.zeros(net.n, bool)
    has_edge[net.u[ok]] = True
    has_edge[net.v[ok]] = True
    ids = np.flatnonzero(has_edge)
    dtree = cKDTree(np.c_[net.x[ids], net.y[ids]])
    # 車の道の節点ごとの「300 m 以内（直線）のバスが遠い人」（行き先の選び方にだけ使う）
    wt = uncovered_w > 0
    wtree = cKDTree(np.c_[walk.x[wt], walk.y[wt]])
    wv = uncovered_w[wt]
    near = wtree.query_ball_point(np.c_[net.x[ids], net.y[ids]], r=rules.walk_m)
    score = np.zeros(net.n)
    score[ids] = [wv[lst].sum() if lst else 0.0 for lst in near]
    from pyproj import Transformer
    tr = Transformer.from_crs(D.CRS_LL, D.CRS_M, always_xy=True)
    sx, sy = tr.transform(st["lon"].to_numpy(), st["lat"].to_numpy())
    snap_d, snap_i = dtree.query(np.c_[sx, sy])
    deg = np.bincount(np.r_[net.u[ok], net.v[ok]], minlength=net.n)
    speed = net.speed()
    cands, log = [], []
    for s in range(len(st)):
        rec = {"station": s, "snap_m": float(snap_d[s]), "n_out_and_back": 0, "n_loop": 0, "reason_none": ""}
        if snap_d[s] > rules.station_snap_m:
            rec["reason_none"] = "no_road"
            log.append(rec)
            continue
        src = int(ids[snap_i[s]])
        lim = rules.one_way_km * 1000
        d_out, p_out = dijkstra(m, indices=src, return_predecessors=True, limit=lim)
        d_back, p_back = dijkstra(mt, indices=src, return_predecessors=True, limit=lim)
        reach = np.flatnonzero(np.isfinite(d_out) & np.isfinite(d_back) & (d_out >= rules.min_target_m) & (score > 0))
        rec["reachable_far_people"] = float(score[reach].max()) if len(reach) else 0.0
        order = reach[np.argsort(-score[reach])]
        picked = []
        for t in order:
            if len(picked) >= rules.n_targets:
                break
            if all(math.hypot(net.x[t] - net.x[q], net.y[t] - net.y[q]) >= rules.target_spacing_m for q in picked):
                picked.append(int(t))
        for t in picked:
            out = _path_edges(p_out, src, t, emat)
            back = _reverse_pred_path(p_back, src, t, emat)   # p_back は転置の網の先行: t → src の道
            if out is None or back is None:
                continue
            cands.append(_make(net, len(cands), s, "往復", out, back, speed, deg, t, ok))
            rec["n_out_and_back"] += 1
        # 循環: 行き先 2 か所 A → B を回る（1 周 ≤ loop_km）
        top = picked[: rules.n_loop_targets]
        for i, a in enumerate(top):
            d_a, p_a = dijkstra(m, indices=a, return_predecessors=True, limit=rules.loop_km * 1000)
            for b in top[i + 1:]:
                best = None
                for x1, x2 in ((a, b), (b, a)):
                    if x1 == a:
                        dab, pab = d_a[b], p_a
                    else:
                        d_b, pab = dijkstra(m, indices=b, return_predecessors=True, limit=rules.loop_km * 1000)
                        dab = d_b[a]
                    tot = d_out[x1] + dab + d_back[x2]
                    if np.isfinite(tot) and tot <= rules.loop_km * 1000 and (best is None or tot < best[0]):
                        best = (tot, x1, x2, pab)
                if best is None:
                    continue
                _, x1, x2, pab = best
                e1 = _path_edges(p_out, src, x1, emat)
                e2 = _path_edges(pab, x1, x2, emat)
                e3 = _reverse_pred_path(p_back, src, x2, emat)
                if e1 is None or e2 is None or e3 is None:
                    continue
                # 行きと帰りがほとんど同じ道なら循環ではない（往復と同じ）ので外す
                und = lambda es: {(min(net.u[e], net.v[e]), max(net.u[e], net.v[e])) for e in es}  # noqa: E731
                if len(und(e1) & und(e3)) > 0.5 * max(len(und(e1)), 1):
                    continue
                cands.append(_make(net, len(cands), s, "循環", e1 + e2, e3, speed, deg, None, ok))
                rec["n_loop"] += 1
        log.append(rec)
    for c in cands:
        c.overlap, c.overlap_with = _overlap(net, c.edges, sys_len)
    return cands, pd.DataFrame(log)


def _reverse_pred_path(p_back: np.ndarray, src: int, t: int, emat: dict) -> list | None:
    """転置の網で src から求めた先行の表から、t → src の道（元の向きの辺）を作る。"""
    out = []
    cur = t
    while cur != src:
        p = p_back[cur]
        if p < 0:
            return None
        e = emat.get((cur, p))
        if e is None:
            return None
        out.append(e)
        cur = p
    return out


def _make(net: DriveNet, cid, s, kind, out, back, speed, deg, far, ok) -> Candidate:
    edges = out + back
    out_m = float(net.length[out].sum()) if out else 0.0
    back_m = float(net.length[back].sum()) if back else 0.0
    run = float((net.length[edges] / 1000 / speed[edges] * 60).sum())
    wc = net.width_class[edges]
    narrow = float(net.length[edges][wc == 2].sum())
    unk = float(net.length[edges][(wc == 0) | (wc == 6)].sum())
    return Candidate(cid, s, kind, edges, out_m / 1000, back_m / 1000, (out_m + back_m) / 1000, run,
                     np.array([], int), [], far, bool(far is not None and deg[far] <= 2), narrow, unk, 0.0, "")


def _overlap(net: DriveNet, edges: list, sys_len: dict) -> tuple[float, str]:
    """既存の 1 系統との重なりの最大（候補の道のりに占める割合、系統の道のりに占める割合の大きい方）。"""
    seen, total = {}, 0.0
    shared: dict[int, float] = {}
    for e in edges:
        k = (min(net.u[e], net.v[e]), max(net.u[e], net.v[e]))
        if k in seen:
            continue
        seen[k] = True
        total += net.length[e]
        for s in net.systems[e]:
            shared[s] = shared.get(s, 0.0) + net.length[e]
    best, who = 0.0, ""
    for s, sh in shared.items():
        r = max(sh / max(total, 1.0), sh / max(sys_len.get(s, 1e9), 1.0))
        if r > best:
            best, who = r, s
    return best, who


def system_lengths(net: DriveNet) -> dict:
    out: dict[int, float] = {}
    seen = set()
    for e in range(len(net.u)):
        if not net.systems[e]:
            continue
        k = (min(net.u[e], net.v[e]), max(net.u[e], net.v[e]))
        if k in seen:
            continue
        seen.add(k)
        for s in net.systems[e]:
            out[s] = out.get(s, 0.0) + net.length[e]
    return out


# ---------------------------------------------------------------- 運行・電池・充電器

def vehicle(variant: str):
    from . import jp_ops as O
    return O.SMALL if variant == "small_ev" else O.MIDSIZE


def energy(c: Candidate, net: DriveNet, z: np.ndarray, v) -> None:
    """1 周の走行の電力量（坂・回生込み、補機を除く）。季節で変わらない部分。"""
    from . import jp_ops as O
    e = O.cycle_energy(c.edges, net.length, z[net.u], z[net.v], 0.0, v, "春秋")
    c.drive_kwh = {s: e["drive"] for s in O.SEASONS}
    c.climb_m = e["climb_m"]


def operations(c: Candidate, rules: Rules, depot_km: float, v) -> None:
    """折り返しの充電の時間（分）を、いちばん厳しい季節の 1 日の電池の不足が使える電池に収まる最短に決め、
    台数（運行間隔の上限 20 分）と充電器を出す（候補を絞るための見積もり。選んだ路線は tsh.jp_ops で 1 台ずつ計算する）。"""
    from . import jp_ops as O
    usable = v.battery_kwh * (1 - rules.soc_floor)
    far = rules.far_turn_min if c.kind == "往復" else 0.0
    c.depot_km = depot_km
    c.depot_kwh = {s: depot_km * v.kwh_per_km + v.aux_kw[s] * depot_km / rules.depot_kmh for s in O.SEASONS}
    L = rules.layover_min
    while True:
        cyc = c.run_min + L + far
        n_cycles = rules.service_h * 60 / cyc
        charge = rules.charger_kw * L / 60
        per = {s: n_cycles * max(c.drive_kwh[s] + v.aux_kw[s] * cyc / 60 - charge, 0.0) + c.depot_kwh[s]
               for s in O.SEASONS}
        worst = max(per, key=per.get)
        deficit = per[worst]
        if deficit <= usable * rules.battery_margin or L >= rules.max_layover_min:
            break
        L += 1.0
    c.layover_min = L
    c.cycle_min = c.run_min + L + far
    c.cycle_kwh = {s: c.drive_kwh[s] + v.aux_kw[s] * c.cycle_min / 60 for s in O.SEASONS}
    c.worst_season = worst
    c.floor_buses = int(math.ceil(c.cycle_min / rules.headway_min - 1e-9))
    c.buses = c.floor_buses
    c.chargers = int(math.ceil(L / rules.headway_min))
    c.daily_km_per_bus = rules.service_h * 60 / c.cycle_min * c.cycle_km + depot_km
    c.deficit_kwh = deficit
    c.usable_kwh = usable
    c.battery_ok = deficit <= usable * rules.battery_margin


# ---------------------------------------------------------------- カバー

def stops_and_cover(cands: list[Candidate], net: DriveNet, walk: A.WalkNet, rules: Rules, mats: dict) -> None:
    """新しい停留所を置き、平地・坂ありの版ごとに「歩いて walk_m_compare 以内の節点・停留所までの道のり・
    その停留所から駅までの乗車の分」を持つ。乗車の分: 往復は駅までの近い向き（道の反対側の停留所に乗るとする）、
    循環は 1 方向なので、駅まで回る残りの道のり。速さは路線の平均。"""
    lim = rules.walk_m_compare
    empty = (np.array([], int), np.array([]), np.array([]))
    for c in cands:
        pts = _place_stops(net, c.edges, rules.stop_spacing_m)
        px = np.array([p[0] for p in pts])
        py = np.array([p[1] for p in pts])
        cum = np.array([p[2] for p in pts])
        L = c.cycle_km * 1000
        ivt_m = np.minimum(cum, L - cum) if c.kind == "往復" else L - cum
        kmh = c.cycle_km / max(c.run_min / 60, 1e-9)
        ivt = ivt_m / 1000 / kmh * 60
        j, off = walk.snap(px, py)
        keep = off <= 60
        best: dict[int, float] = {}
        for jj, tt in zip(j[keep], ivt[keep], strict=True):
            best[int(jj)] = min(best.get(int(jj), 1e9), float(tt))
        j = np.array(sorted(best), int)
        c.stop_nodes = j
        c.stop_ll = [[round(float(walk.lon[k]), 6), round(float(walk.lat[k]), 6)] for k in j]
        if len(j) == 0:
            c.cover = {"flat": empty, "slope": empty}
            continue
        df, _, sf = dijkstra(mats["flat"], indices=j, min_only=True, limit=lim, return_predecessors=True)
        a, _, sa = dijkstra(mats["slope"], indices=j, min_only=True, limit=lim, return_predecessors=True)
        b = dijkstra(mats["slope_t"], indices=j, min_only=True, limit=lim)
        ds = np.maximum(a, b)
        out = {}
        for mode, dd, src in (("flat", df, sf), ("slope", ds, sa)):
            k = np.flatnonzero(np.isfinite(dd))
            t = np.array([best.get(int(x), np.nan) for x in src[k]])
            t = np.where(np.isfinite(t), t, np.nanmax(list(best.values())))
            out[mode] = (k, dd[k], t)
        c.cover = out


def _ck(mode: str) -> str:
    """覆う節点の距離の種類。「本数も考える」（freq）は、歩く距離は平地と同じで、遠い人の数え方だけが違う。"""
    return "flat" if mode == "freq" else mode


def covered_nodes(c: Candidate, mode: str, t: float) -> np.ndarray:
    k, d = c.cover[_ck(mode)][0], c.cover[_ck(mode)][1]
    return k[d <= t]


# ---------------------------------------------------------------- 整数計画

def _agg(weights: np.ndarray, sets: list, cost: np.ndarray, group: np.ndarray, budget: int):
    inst = Instance(weights, sets, cost, group, budget, None)
    a, w, _ = aggregate_cells(inst)
    return a, w


def ride_sets(cands: list[Candidate], key: tuple) -> tuple[np.ndarray, list, np.ndarray]:
    """利用者の目的のための節点の値・路線ごとの節点・路線ごとの追加の値（0）。
    節点の値 = 乗りかえ（路線によらない）+ 誘発（その節点を乗せられる候補の中の最大。誘発は待ち・乗車の時間で
    路線ごとに違うので、整数計画では節点ごとの最大で近似する。案の利用者の数え方 plan_riders と同じ）。"""
    n = max((int(c.riders[key]["nodes"].max()) + 1 for c in cands if len(c.riders[key]["nodes"])), default=1)
    shift = np.zeros(n)
    ind = np.zeros(n)
    sets = []
    for c in cands:
        r = c.riders[key]
        shift[r["nodes"]] = r["shift"]
        np.maximum.at(ind, r["nodes"], r["induced"])
        sets.append(r["nodes"])
    return shift + ind, sets, np.zeros(len(cands))


def solve(cands: list[Candidate], weights: np.ndarray, mode: str, t: float, budget: int, rules: Rules,
          ride_key: tuple | None = None, objective: str = "cover", min_cover: float | None = None,
          stage2_ride: bool = False) -> dict:
    """予算つき最大被覆（tsh.p4_optimality と同じ定式化）+ 駅ごとの充電器の制約。
    objective = "cover": 新しくカバーする人を最大化。stage2_ride なら 2 段目で カバー ≥ second_stage_keep × C* のまま
      推定利用者（乗りかえ + 誘発。ride_key の版・ケース）を最大化する。
    objective = "ride": 推定利用者を最大化（min_cover があれば カバー ≥ min_cover。ε 制約法のトレードオフ）。
    利用者の目的: Σ_節点 乗りかえ_i z_i + Σ_路線 誘発_r x_r、z_i ≤ Σ_{i を乗せられる r} x_r（同じ人を 2 回数えない）。"""
    cov = [covered_nodes(c, mode, t) for c in cands]
    cov = [k[weights[k] > 0] for k in cov]
    cost = np.array([c.buses for c in cands])
    group = np.array([c.station for c in cands])
    a, w = _agg(weights, cov, cost, group, budget)
    n_r, n_k = a.shape[1], a.shape[0]
    use_ride = ride_key is not None and (objective == "ride" or stage2_ride)
    if use_ride:
        val, rsets, ind = ride_sets(cands, ride_key)
        b, v = _agg(val, [s_[val[s_] > 0] for s_ in rsets], cost, group, budget)
        n_m = b.shape[0]
    else:
        b, v, ind, n_m = None, np.zeros(0), np.zeros(n_r), 0
    nv = n_r + n_k + n_m
    eye_k = csr_matrix((np.ones(n_k), (np.arange(n_k), n_r + np.arange(n_k))), shape=(n_k, nv))
    cons = [LinearConstraint(hstack([-a, csr_matrix((n_k, n_k + n_m))], format="csr") + eye_k, -np.inf, 0.0),
            LinearConstraint(np.r_[cost.astype(float), np.zeros(n_k + n_m)][None, :], -np.inf, budget)]
    if n_m:
        eye_m = csr_matrix((np.ones(n_m), (np.arange(n_m), n_r + n_k + np.arange(n_m))), shape=(n_m, nv))
        cons.append(LinearConstraint(hstack([-b, csr_matrix((n_m, n_k + n_m))], format="csr") + eye_m, -np.inf, 0.0))
    groups = np.unique(group)
    chg = np.array([c.chargers for c in cands], float)
    gm = csr_matrix((chg, (np.searchsorted(groups, group), np.arange(n_r))), shape=(len(groups), nv))
    cons.append(LinearConstraint(gm, -np.inf, rules.max_chargers))
    integrality = np.r_[np.ones(n_r), np.zeros(n_k + n_m)]
    c_cov = np.r_[np.zeros(n_r), w, np.zeros(n_m)]
    c_ride = np.r_[ind, np.zeros(n_k), v]
    opts = {"time_limit": rules.ilp_time_limit_s, "mip_rel_gap": 1e-4, "disp": False}
    t0 = time.perf_counter()
    if objective == "ride":
        cc = list(cons)
        if min_cover is not None:
            cc.append(LinearConstraint(c_cov[None, :], min_cover, np.inf))
        res = milp(-c_ride, constraints=cc, integrality=integrality, bounds=Bounds(0, 1), options=opts)
    else:
        res = milp(-c_cov, constraints=cons, integrality=integrality, bounds=Bounds(0, 1), options=opts)
    if res.x is None:
        raise RuntimeError(f"整数計画の解が得られない: {res.message}")
    chosen = [int(r) for r in np.flatnonzero(res.x[:n_r] > 0.5)]
    obj = _objective(cov, weights, chosen)
    if objective == "ride":
        ride_obj = float(c_ride @ res.x)
        bound = max(-float(res.mip_dual_bound), ride_obj) if res.mip_dual_bound is not None else float("nan")
        gap = (bound - ride_obj) / max(ride_obj, 1e-9)
    else:
        bound = max(-float(res.mip_dual_bound), obj) if res.mip_dual_bound is not None else float("nan")
        gap = (bound - obj) / max(obj, 1e-9)
    out = {"chosen": chosen, "covered": obj, "upper_bound": bound, "gap": gap, "objective": objective,
           "status": str(res.message), "solve_s": round(time.perf_counter() - t0, 1), "n_candidates": n_r,
           "n_cells": n_k, "buses_used": int(cost[chosen].sum()), "stage": 1}
    if objective == "cover" and stage2_ride and chosen:
        keep = LinearConstraint(c_cov[None, :], rules.second_stage_keep * obj, np.inf)
        res2 = milp(-c_ride, constraints=cons + [keep], integrality=integrality, bounds=Bounds(0, 1), options=opts)
        if res2.x is not None:
            ch2 = [int(r) for r in np.flatnonzero(res2.x[:n_r] > 0.5)]
            out.update({"chosen": ch2, "covered": _objective(cov, weights, ch2), "stage": 2,
                        "stage1_covered": obj, "buses_used": int(cost[ch2].sum()),
                        "stage2_status": str(res2.message)})
    return out


def _objective(cov: list, weights: np.ndarray, chosen: list) -> float:
    if not chosen:
        return 0.0
    return float(weights[np.unique(np.concatenate([cov[r] for r in chosen]))].sum())


# ---------------------------------------------------------------- まとめ

def depot_km_by_station(st: pd.DataFrame, stops: pd.DataFrame, rules: Rules) -> tuple[np.ndarray, int, list]:
    """駅に最も近いバスの営業所・車庫（P11 の停留所名に「営業所・車庫・操車場・出張所」を含むもの）までの
    直線 × depot_detour を、朝と夜に 1 回ずつ（km/日）。返り値: (km, 車庫の数, 駅ごとの車庫の名前)。"""
    dep = stops[stops["name"].fillna("").str.contains(DEPOT_WORDS)].reset_index(drop=True)
    dx, dy = A.stops_xy(dep)
    sx, sy = A.stops_xy(st)
    d, i = cKDTree(np.c_[dx, dy]).query(np.c_[sx, sy])
    return 2 * d / 1000 * rules.depot_detour, len(dep), [str(dep.loc[k, "name"]) for k in i]


PREP_VERSION = "osmfix1-v2-1"
CACHE = D.ROOT / "data" / "jp" / "cache"


def prepare(rules: Rules) -> dict:
    """重い下ごしらえ（人口・歩く網・バス停までの道のり・車の道・候補・停留所とカバー）。data/jp/cache に保存し、
    同じルール・同じ版なら読み直す（TSH_JP_NOCACHE=1 で作り直す）。"""
    import hashlib
    import os
    import pickle
    keys = ("walk_m", "walk_m_compare", "one_way_km", "loop_km", "min_width_class", "small_ev_width_class",
            "stop_spacing_m", "n_targets", "target_spacing_m", "min_target_m", "n_loop_targets", "station_snap_m",
            "depot_detour")
    sig = repr([getattr(rules, k) for k in keys]) + PREP_VERSION + "-".join(D.WARDS)
    osm_path = D.RAW / ("osm_drive" + ("_" + "-".join(D.WARDS) if D.WARDS else "") + ".graphml")
    sig += f"osm={osm_path.exists()}"
    f = CACHE / f"prep_{hashlib.sha1(sig.encode()).hexdigest()[:10]}.pkl"
    if f.exists() and not os.environ.get("TSH_JP_NOCACHE"):
        print("下ごしらえを読み直す:", f.name)
        prep = pickle.loads(f.read_bytes())
        _refresh_station_riders(prep)
        return prep
    wards, area = D.boundary()
    print("境界:", "、".join(wards["ward"]))
    mesh = D.mesh_population(area)
    st = D.stations(area)
    p11 = D.bus_stops_p11(area)
    gtfs = D.bus_stops_gtfs(area)
    stops_all = pd.concat([p11, gtfs], ignore_index=True)
    stops = stops_all[~stops_all["demand_only"]].reset_index(drop=True)
    print(f"メッシュ {len(mesh):,}（人口 {mesh['pop'].sum():,.0f}）、駅 {len(st)}、バス停 {len(stops):,}")
    n13 = D.n13_roads(area)
    walk = A.WalkNet.from_n13(n13)
    walk.set_elevation()
    print("歩く網:", walk.n, "節点、標高", walk.dem_stats)
    pop, mesh_of = A.allocate_population(walk, mesh)
    acc = A.access(walk, stops)
    mats = _mats(walk)
    if osm_path.exists():
        drive = build_drive(D.osm_graph("drive", area), n13)
        drive_source = "OSM（一方通行あり）+ N13 の幅員を空間結合"
    else:
        drive = build_drive_n13(n13)
        drive_source = "N13（OSM が取れなかったため。一方通行の情報なし）"
    print("車の道:", drive_source, len(drive.u), "辺")
    names = attach_existing_systems(drive, D.bus_routes_n07(area), stops)
    sys_len = system_lengths(drive)
    z, _ = D.elevation(drive.lon, drive.lat)
    bad = np.isnan(z)
    if bad.any() and (~bad).any():
        _, j = cKDTree(np.c_[drive.x[~bad], drive.y[~bad]]).query(np.c_[drive.x[bad], drive.y[bad]])
        z[bad] = z[~bad][j]
    depot_km, n_depots, depot_name = depot_km_by_station(st, p11, rules)
    base_w = pop * (acc["flat"] > rules.walk_m)
    pools = {}
    for variant, small in (("base", False), ("small_ev", True)):
        cands, log = generate(drive, walk, st, base_w, rules, small, sys_len)
        stops_and_cover(cands, drive, walk, rules, mats)
        pools[variant] = (cands, log)
        print(f"候補（{variant}）: {len(cands)}")
    prep = {"wards": wards, "area": area, "mesh": mesh, "st": st, "stops": stops,
            "n_stops_demand_only": int(stops_all["demand_only"].sum()), "walk": walk, "pop": pop, "mesh_of": mesh_of,
            "acc": acc, "drive": drive, "drive_source": drive_source, "names": names, "sys_len": sys_len,
            "drive_z": z, "depot_km": depot_km, "n_depots": n_depots, "depot_name": depot_name, "pools": pools,
            "width": _width_stats(drive)}
    CACHE.mkdir(parents=True, exist_ok=True)
    f.write_bytes(pickle.dumps(prep, protocol=pickle.HIGHEST_PROTOCOL))
    return prep


def _refresh_station_riders(prep: dict) -> None:
    """キャッシュの駅の乗降客数を、今の D.stations の数え方で読み直す（駅の並び・場所は同じであることを確かめる）。
    乗降客数は需要（tsh.jp_demand）と表示にだけ使い、候補の路線や車庫の距離には使わないので、キャッシュは作り直さない。"""
    new = D.stations(prep["area"])
    old = prep["st"]
    if len(new) != len(old) or not (new["station_id"].to_numpy() == old["station_id"].to_numpy()).all():
        raise ValueError("駅の並びがキャッシュと違う。TSH_JP_NOCACHE=1 で作り直す")
    for c in ("riders", "riders_year", "boardings_doubled"):
        old[c] = new[c].to_numpy()
    print(f"駅の乗降客数を読み直した（横浜市営地下鉄の乗車人員を 2 倍: {int(new['boardings_doubled'].sum())} 駅、"
          f"合計 {old['riders'].sum():,.0f} 人/日）")


def _mats(walk: A.WalkNet) -> dict:
    mats = {"flat": walk.matrix(False), "slope": walk.matrix(True)}
    mats["slope_t"] = mats["slope"].T.tocsr()
    return mats


def add_riders(cands: list[Candidate], dem, far: dict, rules: Rules, variant: str) -> None:
    """候補ごとの単独の利用者（3 ケース × 平地・坂あり、walk_m）と、需要から決まる台数（中央のケース）。"""
    from . import jp_demand as DM
    from . import jp_ops as O
    v = vehicle(variant)
    o = O.OpsRules()
    for c in cands:
        hw = c.cycle_min / max(c.floor_buses, 1)
        for mode in [m for m in ("flat", "slope", "freq") if m in far]:
            k, d, ivt = c.cover[_ck(mode)]
            m = d <= rules.walk_m
            for case in DM.CASES:
                c.riders[(mode, case.name)] = DM.route_riders(k[m], d[m], ivt[m], c.station, hw, dem,
                                                              far[mode], case)
        r = c.riders[("flat", "mid")]
        daily = float(r["shift"].sum() + r["induced"].sum())
        to_st, from_st = DM.directional(daily)
        need = O.band_buses(to_st, from_st, c.cycle_min, v, o)
        c.buses = max(c.floor_buses, int(need.max()))


def plan_riders(chosen: list[Candidate], key: tuple) -> dict:
    """案の中の路線ごとの利用者。同じ節点を複数の路線が乗せられるときは等分する（tsh.p4_ridership.cover_weights）。
    誘発は、その節点を乗せられる選んだ路線の中の最大（いちばん便利な路線で駅へ行く）。"""
    cnt: dict[int, int] = {}
    ind: dict[int, float] = {}
    for c in chosen:
        r = c.riders[key]
        for i, x in zip(r["nodes"], r["induced"], strict=True):
            cnt[int(i)] = cnt.get(int(i), 0) + 1
            ind[int(i)] = max(ind.get(int(i), 0.0), float(x))
    out = {}
    for c in chosen:
        r = c.riders[key]
        w = np.array([1.0 / cnt[int(i)] for i in r["nodes"]]) if len(r["nodes"]) else np.zeros(0)
        iv = np.array([ind[int(i)] for i in r["nodes"]]) if len(r["nodes"]) else np.zeros(0)
        oth = np.asarray(r.get("other", np.zeros(len(r["nodes"]), bool)), bool)
        out[c.cid] = {"shift": float((r["shift"] * w).sum()), "induced": float((iv * w).sum()),
                      "other": float((r["shift"] * w * oth).sum())}     # 乗りかえのうち、いちばん近い駅が別の駅の人
    return out


TRADEOFF_EPS = (1.0, 0.98, 0.95, 0.9, 0.85, 0.8, 0.7, 0.6, 0.0)


def run(rules: Rules = Rules()) -> dict:
    from . import jp_demand as DM
    t_start = time.perf_counter()
    RESULTS.mkdir(parents=True, exist_ok=True)
    P = prepare(rules)
    st, walk, pop, acc, drive = P["st"], P["walk"], P["pop"], P["acc"], P["drive"]
    d_flat, d_slope = acc["flat"], acc["slope"]
    far = {"flat": A.far_summary(pop, d_flat, (rules.walk_m, rules.walk_m_compare)),
           "slope": A.far_summary(pop, d_slope, (rules.walk_m, rules.walk_m_compare)),
           "straight": A.far_summary(pop, acc["straight"], (rules.walk_m, rules.walk_m_compare))}
    print("バスが遠い人:", json.dumps(far, ensure_ascii=False))
    mats = _mats(walk)
    dem = DM.build(walk, mats, st, P["mesh"], pop, P["mesh_of"])
    print("需要:", json.dumps(dem.fit, ensure_ascii=False), json.dumps(dem.check, ensure_ascii=False))
    # 本数も考える: 平日朝 7〜9 時に 1 時間 2 本未満の停留所は「近い」に数えない（本数が分かる停留所だけ）
    freq, freq_info = D.stop_frequency(P["stops"])
    keep = ~(freq < D.FREQ_MIN)
    d_freq = A.access_flat(walk, P["stops"][keep])
    far["freq"] = A.far_summary(pop, d_freq, (rules.walk_m, rules.walk_m_compare))
    freq_info["far_300"] = far["freq"][f"far_{int(rules.walk_m)}"]
    print("本数も考える:", json.dumps(freq_info, ensure_ascii=False))
    far_mask = {"flat": d_flat > rules.walk_m, "slope": d_slope > rules.walk_m, "freq": d_freq > rules.walk_m}
    DIST = {"flat": d_flat, "slope": d_slope, "freq": d_freq}
    pools = P["pools"]
    for variant, (cands, _) in pools.items():
        v = vehicle(variant)
        for c in cands:
            energy(c, drive, P["drive_z"], v)
            operations(c, rules, float(P["depot_km"][c.station]), v)
        add_riders(cands, dem, far_mask, rules, variant)
    scen = {}
    out_rows = []
    for variant in ("base", "small_ev"):
        cands, _ = pools[variant]
        feas = [c for c in cands if _feasible(c, rules)]
        runs = [(f, t, mode) for f in rules.fleets for t in (rules.walk_m, rules.walk_m_compare)
                for mode in ("flat", "slope")] + [(f, rules.walk_m, "freq") for f in rules.fleets] \
            if variant == "base" else [(50, rules.walk_m, "flat")]
        for f, t, mode in runs:
            w = pop * (DIST[mode] > t)
            main = variant == "base" and t == rules.walk_m
            r = solve(feas, w, mode, t, f, rules, (mode, "mid") if t == rules.walk_m else None, "cover",
                      stage2_ride=t == rules.walk_m)
            r["chosen_cid"] = [feas[i].cid for i in r["chosen"]]
            key = f"{variant}|{f}|{int(t)}|{mode}"
            if t == rules.walk_m:
                chosen = [feas[i] for i in r["chosen"]]
                r["riders"] = {cs.name: plan_riders(chosen, (mode, cs.name)) for cs in DM.CASES}
            scen[key] = r
            rid = r.get("riders", {}).get("mid", {})
            tot = sum(x["shift"] + x["induced"] for x in rid.values())
            print(f"{key}: 新しくカバー {r['covered']:,.0f} 人、ギャップ {r['gap']:.4%}、台数 {r['buses_used']}、"
                  f"路線 {len(r['chosen'])}、利用者（中央）{tot:,.0f} 人/日（{r['solve_s']} 秒）")
            row = {"variant": variant, "fleet": f, "walk_m": int(t), "mode": mode, "far_people": round(float(w.sum())),
                   "new_covered": round(r["covered"]), "upper_bound": round(r["upper_bound"]), "gap": r["gap"],
                   "routes": len(r["chosen"]), "buses_used": r["buses_used"], "stage": r["stage"],
                   "solve_s": r["solve_s"], "main": main, "oneway_share": _oneway_share(drive, [feas[i] for i in r["chosen"]])}
            for cs in DM.CASES:
                rr = r.get("riders", {}).get(cs.name)
                row[f"riders_{cs.name}"] = round(sum(x["shift"] + x["induced"] for x in rr.values())) if rr else None
                row[f"induced_{cs.name}"] = round(sum(x["induced"] for x in rr.values())) if rr else None
            out_rows.append(row)
    sens = pd.DataFrame(out_rows)
    sens.to_csv(RESULTS / "sensitivity.csv", index=False)
    # トレードオフ（ε 制約法。tsh.p4_tradeoff と同じ考え方）: 50 台・300 m・平地で、カバー ≥ ε × C* のまま利用者を最大化
    cands, _ = pools["base"]
    feas = [c for c in cands if _feasible(c, rules)]
    w = pop * (d_flat > rules.walk_m)
    c_star = scen["base|50|300|flat"].get("stage1_covered", scen["base|50|300|flat"]["covered"])
    trade = []
    for eps in TRADEOFF_EPS:
        r = solve(feas, w, "flat", rules.walk_m, 50, rules, ("flat", "mid"), "ride",
                  min_cover=eps * c_star * (rules.second_stage_keep if eps == 1.0 else 1.0) if eps > 0 else None)
        chosen = [feas[i] for i in r["chosen"]]
        rid = {cs.name: plan_riders(chosen, ("flat", cs.name)) for cs in DM.CASES}
        trade.append({"eps": eps, "covered": round(r["covered"]), "cover_share": round(r["covered"] / c_star, 4),
                      **{f"riders_{k}": round(sum(x["shift"] + x["induced"] for x in v.values())) for k, v in rid.items()},
                      "routes": len(chosen), "buses": r["buses_used"], "gap": r["gap"],
                      "stations": len({c.station for c in chosen}), "chosen_cid": [c.cid for c in chosen]})
        print(f"トレードオフ ε={eps}: カバー {r['covered']:,.0f}、利用者（中央）{trade[-1]['riders_mid']:,} 人/日、"
              f"ギャップ {r['gap']:.3%}")
    pd.DataFrame(trade).drop(columns="chosen_cid").to_csv(RESULTS / "tradeoff.csv", index=False)
    result = {"rules": asdict(rules), "far": far, "width": P["width"], "n_depots": P["n_depots"],
              "dem": walk.dem_stats, "n_stops": len(P["stops"]), "n_stops_demand_only": P["n_stops_demand_only"],
              "n_stations": len(st), "drive_source": P["drive_source"], "walk_source": walk.source,
              "population": float(P["mesh"]["pop"].sum()), "wards": list(P["wards"]["ward"]),
              "demand_fit": dem.fit, "demand_check": dem.check, "osm_retry": OSM_RETRY,
              "vehicle_base": asdict(vehicle("base")), "vehicle_small": asdict(vehicle("small_ev")),
              "ops_rules": asdict(_ops_rules(rules)), "odpt_token": bool(D.odpt_token()), "freq": freq_info,
              "odpt_notice": D.ODPT_NOTICE}
    from . import jp_demo
    ops = jp_demo.run_ops(scen, pools, rules, P, dem)
    main = sens[(sens["variant"] == "base") & (sens["fleet"] == 50) & (sens["walk_m"] == rules.walk_m)
                & (sens["mode"] == "flat")].iloc[0]
    o50 = ops.get(50) or ops.get("50") or {}
    result["compare_v2"] = {
        "v2": V2_BASELINE,
        "now": {"drive": P["drive_source"], "far_300": far["flat"][f"far_{int(rules.walk_m)}"]["people"],
                "new_covered": int(main["new_covered"]), "routes": int(main["routes"]),
                "riders_low": int(main["riders_low"]), "riders_mid": int(main["riders_mid"]),
                "riders_high": int(main["riders_high"]), "min_soc_pct": o50.get("min_soc_pct"),
                "max_load_high": o50.get("max_load_high"), "oneway_share": float(main["oneway_share"])},
    }
    result["elapsed_min"] = round((time.perf_counter() - t_start) / 60, 1)
    jp_demo.write(result, rules, st, P["mesh"], pop, P["mesh_of"], d_flat, d_slope, walk, drive, P["stops"], pools,
                  scen, sens, P["names"], P["area"], P["wards"], dem=dem, trade=trade, ops=ops, d_freq=d_freq)
    return result


# v2（2026-12-11、コミット 3ad8526。車の道は N13、一方通行なし）の 50 台・300 m・平地の結果。比べるために残す
V2_BASELINE = {"drive": "N13（一方通行の情報なし。どの道も両向き）", "far_300": 1235696, "new_covered": 201280,
               "routes": 25, "riders_low": 0, "riders_mid": 3243, "riders_high": 6689, "min_soc_pct": 27.5,
               "max_load_high": 1.7, "oneway_share": 0.0}


def _oneway_share(drive, chosen) -> float:
    """選んだ路線の長さのうち、一方通行の道を通る割合（OSM の網のときだけ意味がある。N13 では 0）。"""
    e = np.array([i for c in chosen for i in c.edges], int)
    if not len(e):
        return 0.0
    return round(float(drive.length[e][drive.oneway[e]].sum() / drive.length[e].sum()), 4)


def _ops_rules(rules: Rules):
    from . import jp_ops as O
    return O.OpsRules(soc_floor=rules.soc_floor, charger_kw=rules.charger_kw, max_chargers=rules.max_chargers,
                      max_layover_min=rules.max_layover_min)


OSM_RETRY = ("2026-12-11 13:40〜13:55（UTC）は Overpass の公開サーバー 4 か所がどれも応答しなかった。"
             "14:37〜15:07（UTC）に maps.mail.ru から車の道を取り直せた（74,243 節点・204,935 辺、30 分）。"
             "overpass-api.de はこの環境からの問い合わせを受け付けなくなっていたので使っていない。"
             "歩く道は時間の都合で N13 のまま（OSM の歩く網は取っていない）。")


def _feasible(c: Candidate, rules: Rules) -> bool:
    return all(v["ok"] for v in checks(c, rules).values())


def checks(c: Candidate, rules: Rules) -> dict:
    """1 路線の制約の確認（値・上限・可否）。デモと CSV の「全路線 × 全制約」の表と同じもの。"""
    one_way = max(c.out_km, c.back_km) if c.kind == "往復" else c.cycle_km
    lim = rules.one_way_km if c.kind == "往復" else rules.loop_km
    return {
        "道のり": {"value": round(one_way, 2), "limit": lim, "unit": "km", "ok": one_way <= lim + 1e-9,
                 "note": "往復は片道、循環は 1 周"},
        "既存系統との重なり": {"value": round(c.overlap, 3), "limit": rules.max_overlap, "unit": "割合",
                       "ok": c.overlap <= rules.max_overlap},
        "電池（1日の不足・見積もり）": {"value": round(c.deficit_kwh, 1), "limit": round(c.usable_kwh * rules.battery_margin, 1),
                       "unit": "kWh",
                       "ok": c.battery_ok,
                       "note": f"いちばん厳しい季節（{c.worst_season}）。坂・回生・冷暖房込み、折り返し充電 {c.layover_min:.0f} 分 × "
                               f"{rules.charger_kw:.0f} kW、車庫往復 {c.depot_km:.1f} km 込み。下限 SOC {rules.soc_floor:.0%} より上で数える"},
        "駅の充電器": {"value": c.chargers, "limit": rules.max_chargers, "unit": "基（この路線）", "ok": c.chargers <= rules.max_chargers,
                  "note": "駅ごとの合計 ≤ 4 は整数計画の制約"},
        "道路幅（5.5m以上）": {"value": round(c.narrow_m), "limit": 0, "unit": "m（3〜5.5m の区間）", "ok": True,
                         "note": "base 版は 0。small_ev 版だけ 3〜5.5m を通る（小型EVなら可・現地確認要）"},
    }


def _width_stats(net: DriveNet) -> dict:
    tot = float(net.length.sum())
    out = {}
    for k in range(0, 7):
        out[D.WIDTH_CLASS.get(k, "照合なし")] = round(float(net.length[net.width_class == k].sum()) / tot, 4)
    return {"share_by_length": out, "edges": int(len(net.u)), "km": round(tot / 1000)}


if __name__ == "__main__":
    r = run()
    print(json.dumps({k: v for k, v in r.items() if k != "rules"}, ensure_ascii=False, indent=1))
