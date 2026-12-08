"""問題4: フィーダー路線網・台数・時刻表・充電計画・カバー率・制約の確認を作る（python -m tsh.p4_report で書き出す）。

材料は tsh.p4_data（人口・使ってよい道・既存の路線・駅の需要）と tsh.p4_stations（駅の表）。
方法の組み合わせは Strategy で切り替える（tsh.p4_compare で単純な方法と比べる）。

1. 駅: デリー市内・需要 > 0 の駅すべて（カバー最大化の版。本番 main は 2 万以上）を、不足の度合い gap（または需要だけ）の順に候補にする
2. 路線: 駅ごとに往復（片道 ≤ 7 km）と循環（1 周 ≤ 7 km）の候補を作り、新しくカバーする人の多い順に
   （この版は 1 駅の本数に上限なし。main は 3 本まで）
   （または人口を見ない放射状の 3 本）。既存の 1 系統（上り・下りをまとめる）と 70% を超えて同じ道を通る候補は外す。
   候補は行き先 80 か所への最短の往復に、経由地を 1 つ入れた往復・未カバーの人の多い道を通る往復・循環を足す
   （tsh.p4_candidates、docs/p4_candidates.md の「a80 + b + c + d」）
3. 路線網: 本番は 2 段の整数計画（全候補から。この版は 1 駅の本数に上限なし・最低限の運行（30 分間隔）が
   500 台すべてに収まる。main は 1 駅 3 本まで・20 分間隔・500 台の 60%）:
   新しくカバーする人の最大 C* を求め、カバー ≥ 99.75% C* で推定利用者を最大にする（tsh.p4_tradeoff.two_stage）。
   select="greedy" は 新しくカバーする人 ÷ 最低限の台数 の大きい順（前の版。路線を作れない駅は自然に外れる）
4. 台数: 夕方 18 時（いちばん遅い）で平方根の法則（または均等）。時間帯ごとの台数も同じ λ の平方根の法則
5. 時刻表と電池: tsh.p4_schedule で 1 台ずつ計算。駅の端の折り返しで充電、休むバスも充電
6. 運用の現実味（docs/p4_operations.md）:
   - 一方通行: 道の網は向きを持つ（tsh.p4_data.road_digraph）。往復の帰りは別に最短経路を求め、循環は通れる向きに回る
   - 駅の端の充電器: 駅ごとに、時間帯ごとの路線の充電器の和の最大を数え、MAX_CHARGERS_PER_STATION 基を超える駅は
     路線ごとに使える数を決めて計算し直す（折り返しの充電が減り、足りなければ需要の少ない時間帯の台数を減らす）
   - 車庫との回送: 駅に最も近いバスの車庫（GTFS の停留所名から）まで、直線 × DEPOT_DETOUR を朝・夜に 1 回ずつ走る

台数を配る需要（Strategy.fleet_demand）: 本番は推定利用者 d_r(h) = R_r × 形_r(h)。R_r は 1 日の利用者
（tsh.p4_riders: 既存の乗りかえ + 増える分の中央）、形_r(h) は人口ベースの需要の時間の割り振り。人口ベース（前の版）は
d_r(h) = FEEDER_SHARE × 駅の入場 + 出場(h) × 路線が新しくカバーする人 / 駅の 3.5 km 圏の人口。
増える分は運行間隔に依存するので、台数 → 利用者 → 台数 を最大 FLEET_ITER 回繰り返す。
1 周の時間（tsh.p4_route_speed。docs/p4_route_speed.md）: 路線が通る道の辺ごとに、向きの合う GPS 区間の時間ごとの
速さを当て（当たらない辺は駅まわりの速さ v_s(h)）、走る時間 = Σ 辺の長さ / 辺の速さ(h)。遅い日に備え、折り返しに
（路線の 85% の日の時間 − 中央値）の余裕を足す。1 周 = 走る時間 + 余裕 + 折り返し 5 分（往復は両端）。
前の版（Strategy(route_speed=False, speed_direction=False, speed_p85="off")）は 1 周の道のり / v_s(h) + 折り返し。
"""
from __future__ import annotations

import time
from dataclasses import dataclass
from functools import lru_cache

import networkx as nx
import numpy as np
import pandas as pd
from scipy.spatial import cKDTree

from . import common as C
from . import p4_candidates as CAND
from . import p4_data as DATA
from . import p4_fleet as F
from . import p4_optimality as OPT
from . import p4_routes as R
from . import p4_schedule as S
from . import p4_speed as V
from . import p4_stations as ST

RESULTS = C.RESULTS / "p4"
FLEET = 500
FEEDER_SHARE = 0.15
PEAK_HOUR = 18
BANDS = {"early 6-8": (6, 8), "am peak 8-11": (8, 11), "midday 11-16": (11, 16),
         "pm peak 16-20": (16, 20), "evening 20-22": (20, 22)}
CATCHMENT_M = 3500
N_TARGETS = 40
LOOP_TARGETS = 12
LOOP_PAIRS = 60
ILP_TIME_LIMIT_S = 120.0
TARGET_SPACING_M = 700
MAX_COPY = 0.7      # どの 1 本の既存系統（上り・下りをまとめる）とも、道のりの 70% を超えて同じ道を通らない
# 最低限の運行（30 分間隔）に使う台数の上限の割合。カバー最大化の版は 1.0（500 台すべて）。本番（main）は 0.6
# （20 分間隔。残りは利用者の多い路線の本数を増やすのに）
BASE_SHARE = 1.0
LAYOVER_MIN = 5.0
RADIAL_SECTORS = 6
# 駅の端の充電器の上限。駅の脇のバスの乗り場に 120 kW の充電器を 4 基（4 × 120 = 480 kW。配電用の変圧器
# 500 kVA 1 台に収まる。12 m のバス 4 台分の場所は約 60 m）。この版は 1 駅の路線の本数に上限が無いので、
# 路線が 5 本以上の駅では「路線ごとに 1 基以上」では収まらない。その駅は 4 基を路線どうしで順番に使う
# （_share_station: 1 本ずつ、先に決めた路線の充電の時間を見て空いている充電器だけで充電し、発車を数分ずらす）
MAX_CHARGERS_PER_STATION = 4
# 車庫との回送: 駅に最も近いバスの車庫までの直線距離 × DEPOT_DETOUR（道の遠回り。都市の道では 1.3 前後）を、
# 朝（車庫 → 駅）と夜（駅 → 車庫）に 1 回ずつ。DEPOT_KM_PER_DAY を数にすると、どの駅も同じ km にする
DEPOT_DETOUR = 1.3
DEPOT_KM_PER_DAY: float | None = None
FLEET_ITER = 3      # 台数 → 利用者 → 台数 を繰り返す最大の回数（増える分は運行間隔で変わる）
STOP_DEDUP_M = 50   # 往復の帰りのバス停のうち、行きのバス停から 50 m 以内のもの（道の向かい側）は同じ停留所とする


@dataclass(frozen=True)
class Strategy:
    name: str = "ours"
    station_rule: str = "gap"          # gap: 需要 / (1 + 既存の便)、demand: 需要だけ
    target_rule: str = "coverage"      # coverage: 新しくカバーする人、radial: 人口を見ない放射状
    fleet_rule: str = "sqrt"           # sqrt: 平方根の法則、equal: 均等
    loops: bool = True
    n_stations: int | None = None      # None なら候補の駅すべて（路線網の段で台数に入るものが残る）
    stations: tuple[str, ...] = ()     # 駅名で指定する（要項「どの駅の組でも動くこと」）。空なら候補から選ぶ
    select: str = "ilp"                # ilp: 全候補から整数計画で選ぶ、greedy: 駅ごとに 3 本へ絞ってから比の貪欲法
    oneway: bool = True                # False: 一方通行を無視する（前の版。比べるため）
    charger_cap: int | None = MAX_CHARGERS_PER_STATION   # 駅の端の充電器の上限（None なら上限なし）
    depot: bool = True                 # 車庫との回送を電池の計算に入れる
    max_any_bus: float | None = None   # どれかの既存バスが走る道の割合の上限（None: 使わない。tsh.p4_overlap）
    # True（本番）: 「1 本の既存路線のコピー」（MAX_COPY）を、GTFS の上り・下りを 1 系統にまとめて数える。
    # False: 上り・下りを別の路線として数える前のルール（比べるため。docs/p4_overlap.md）
    copy_merge_directions: bool = True
    # 台数を配る需要 d_r: riders（本番）= 推定利用者（tsh.p4_riders: 既存の乗りかえ + 増える分の中央）、
    # population = 人口ベース（FEEDER_SHARE × 駅の乗降 × 新しくカバーする人 / 圏域の人口。前の版）。
    # どちらも時間ごとの形は人口ベースの割り振りを使う。路線の選び方（整数計画）は変えない
    fleet_demand: str = "riders"
    # 路線を名前（"駅 #k"。plan_station の候補の並び）で決め打ちする（tsh.p4_tradeoff で、カバーと利用者の兼ね合いの
    # 曲線上の点を最後まで計画するため）。空なら路線網の段で選ぶ（本番）
    fixed_routes: tuple[str, ...] = ()
    # 路線の選び方の 2 段目（select="ilp" のとき。tsh.p4_tradeoff.two_stage）: (1) 新しくカバーする人の最大 C* を求め、
    # (2) カバー ≥ (1 − coverage_slack) C* を保ったまま、候補ごとの推定利用者（最低限の運行での値）の合計を最大にする。
    # 0 なら (1) だけ（前の版。tsh.p4_compare の max_coverage_only）。0.25% はカバーと利用者の兼ね合いの曲線の
    # 「中間」（docs/p4_tradeoff.md）: カバーをほとんど減らさずに利用者を増やせる
    coverage_slack: float = 0.0025
    # 所要時間（tsh.p4_route_speed）: route_speed = 路線が通る道の GPS の速さ（False: 駅まわりの平均の速さ。前の版）、
    # speed_direction = 駅へ向かう向き・離れる向きの区間を分ける（False: 道の軸が合えば両方の向きを混ぜる）、
    # speed_p85 = 遅い日（85%）への備え: off（中央値）、run（1 周の時間を 85% に）、
    # buffer（走る時間は中央値、折り返しに 85% − 中央値 の余裕。台数・時刻表の 1 周は run と同じ）
    route_speed: bool = True
    speed_direction: bool = True
    speed_p85: str = "buffer"
    # 候補を増やす方法（tsh.p4_candidates、docs/p4_candidates.md）。本番は「a80 + b + c + d」:
    # a. 行き先 40 → 80（間隔 700 → 500 m）、b. 経由地を 1 つ入れた往復（行き先までの最短の 1.6 倍以下、1 駅 60 組）、
    # c. 未カバーの人を重みにした最短経路（α = 0.5, 0.8）、d. 循環の行き先 12 → 24・組 60 → 180。
    # 前の候補（どれもオフ）は CANDIDATES_OFF（tsh.p4_compare の no_extra_candidates）
    n_targets: int = 80                         # a. 行き先の数（前は N_TARGETS = 40）
    target_spacing_m: float = 500.0             # a. 行き先どうしの最小の間隔（前は TARGET_SPACING_M = 700）
    via: bool = True                            # b. 経由地を 1 つ入れた往復
    via_max_pairs: int = 60                     # b. 1 駅で作る経由地 × 行き先の組の上限
    via_max_detour: float = CAND.VIA_MAX_DETOUR  # b. 経由地を通る行き ÷ 行き先までの最短 の上限（1.6）
    pop_alphas: tuple[float, ...] = (0.5, 0.8)  # c. 未カバーの人を重みにした最短経路の α（空ならオフ）
    loop_targets: int = 24                      # d. 循環に使う行き先の数（前は LOOP_TARGETS = 12）
    loop_pairs: int = 180                       # d. 循環で試す行き先の組の数（前は LOOP_PAIRS = 60）
    ilp_time_limit: float = ILP_TIME_LIMIT_S
    # 道の判定（この版 feat/p4-final-oneway の本番、メンターの「一方通行は車道 6 m でよい」の確認が前提）:
    # True = 一方通行の道は片方向分（OSM の車線 2 以上、PWD の車線 2 以上 / ROW 12 m 以上。Papli の実測は 6 m のまま）
    # で使ってよい（tsh.p4_data.load_roads）。False = 今までの判定（tsh.p4_compare の no_oneway_6m）。
    # 道の網が変わるので、Context もこの値で作る（load_context(oneway_6m=...)）
    oneway_6m: bool = True


# 候補を増やす前（main fa1a34d まで）の候補の作り方。Strategy(**CANDIDATES_OFF) で前の候補に戻る
CANDIDATES_OFF = {"n_targets": N_TARGETS, "target_spacing_m": float(TARGET_SPACING_M), "via": False,
                  "pop_alphas": (), "loop_targets": LOOP_TARGETS, "loop_pairs": LOOP_PAIRS}
# 路線ごとの所要時間の前（駅まわりの平均の速さ、遅い日の余裕なし）
ROUTE_SPEED_OFF = {"route_speed": False, "speed_direction": False, "speed_p85": "off"}


@dataclass
class Context:
    pop: pd.DataFrame
    g: nx.Graph
    xy: dict
    node_ids: np.ndarray
    tree: cKDTree
    links: pd.DataFrame
    city: pd.Series
    stations: pd.DataFrame
    demand_h: pd.DataFrame
    g_undirected: nx.Graph | None = None      # 一方通行を無視した網（Strategy.oneway = False で使う）
    depots: np.ndarray | None = None          # バスの車庫の座標（UTM）
    speed_model: object | None = None        # tsh.p4_route_speed.SpeedModel（使うときに作る）
    link_days: pd.DataFrame | None = None     # 区間 × 日 × 時（tsh.p4_link_days。使うときに読む）
    local_ratio: dict | None = None           # 駅 → 駅まわりの 85% / 中央値（24）
    hours_cache: dict | None = None           # (路線の節点, 方法) → route_hours の結果（同じ候補を 2 回数えるので）
    edge_u: dict | None = None                # 道ごとの未カバーの人（0〜1。Strategy.pop_alphas で使う）
    oneway_6m: bool = True                    # 道の網を一方通行 6 m の判定で作ったか（Strategy.oneway_6m と合わせる）


@lru_cache(maxsize=1)
def line_of() -> dict:
    """GTFS の route_id → 上り・下りをまとめた系統の名前（route_short_name の末尾の UP / DOWN を外す）。"""
    rt = C.routes()
    return {k: R.line_name(v) for k, v in zip(rt.route_id, rt.route_short_name.astype(str), strict=True)}


def outside_as_served(pop: pd.DataFrame, boundary) -> pd.DataFrame:
    """デリー市の外の人口のマスは served（今バスが使える）とみなす。市の外（ノイダ・グルガオンなど）は GTFS に
    バス停が無く、バスが無いように見えるだけなので、「新しくカバーする人」に数えない（2026-12-05 に、
    市の外の 2.6 万人を数え、分母も市の外を含めて 1,080 万人としていたのを直した。市の中は 586 万人）。"""
    import shapely
    inside = shapely.contains_xy(boundary, pop.x.to_numpy(), pop.y.to_numpy())
    return pop.assign(served=pop.served.to_numpy() | ~inside, in_delhi=inside)


def load_context(oneway_6m: bool = True) -> Context:
    """oneway_6m: 道の網の判定（Strategy.oneway_6m。tsh.p4_data.load_roads）。"""
    boundary = DATA.to_utm_geom(ST.delhi_boundary())
    pop = outside_as_served(DATA.load_population(), boundary)
    g, xy = DATA.road_digraph(oneway_6m)
    node_ids = np.array(list(xy))
    tree = cKDTree(np.array([xy[n] for n in node_ids]))
    links = V.load_links()
    t = pd.read_parquet(ST.TABLE)
    t = t[t.in_delhi & (t.demand >= ST.MIN_DEMAND)].copy()
    t["gap"] = t.demand / (1.0 + t.bus_departures)
    return Context(pop, g, xy, node_ids, tree, links, V.city_speed(links), t,
                   DATA.hourly_demand(t.stop_id.tolist()), DATA.undirected(g), DATA.depot_xy(),
                   oneway_6m=oneway_6m)


def _graph(ctx: Context, s: Strategy) -> nx.Graph:
    if s.oneway or not ctx.g.is_directed():
        return ctx.g
    if ctx.g_undirected is None:
        ctx.g_undirected = DATA.undirected(ctx.g)
    return ctx.g_undirected


def depot_km(ctx: Context, sx: float, sy: float, s: Strategy) -> float:
    """1 台・1 日の車庫との回送の km（朝 + 夜）。"""
    if not s.depot:
        return 0.0
    if DEPOT_KM_PER_DAY is not None or ctx.depots is None or not len(ctx.depots):
        return float(DEPOT_KM_PER_DAY or 0.0)
    d = float(np.min(np.hypot(ctx.depots[:, 0] - sx, ctx.depots[:, 1] - sy)))
    return 2 * DEPOT_DETOUR * d / 1000


def candidate_stations(ctx: Context, s: Strategy) -> pd.DataFrame:
    if s.stations:
        missing = set(s.stations) - set(ctx.stations.stop_name)
        if missing:
            raise ValueError(f"候補（デリー市内・需要 {ST.MIN_DEMAND:,} 以上 = 0 より大きい）に無い駅: {sorted(missing)}")
        return ctx.stations[ctx.stations.stop_name.isin(s.stations)]
    key = "gap" if s.station_rule == "gap" else "demand"
    t = ctx.stations.sort_values(key, ascending=False)
    return t.head(s.n_stations) if s.n_stations else t


def _coverage_targets(ctx: Context, cand: list, lp: pd.DataFrame, n_targets: int = N_TARGETS,
                      spacing_m: float = TARGET_SPACING_M) -> list:
    """既存のバス停から遠く、人の多いところの近くの交差点（互いに spacing_m 以上離す。人の多い順）。"""
    cxy = np.array([ctx.xy[n] for n in cand])
    un = lp[~lp.served]
    if un.empty:
        return []
    ut = cKDTree(np.c_[un.x, un.y])
    w = un["pop"].to_numpy()
    score = np.array([w[ix].sum() for ix in ut.query_ball_point(cxy, r=R.WALK_M)])
    picked: list[int] = []
    for k in np.argsort(-score):
        if score[k] <= 0 or len(picked) >= n_targets:
            break
        if all(np.hypot(*(cxy[k] - cxy[j])) >= spacing_m for j in picked):
            picked.append(k)
    return [cand[k] for k in picked]


def _radial_targets(ctx: Context, dist: dict, sx: float, sy: float) -> list:
    """比較用: 人口を見ず、駅のまわりを 6 方向に分けて、それぞれで道のりが最も長い交差点。"""
    best: dict[int, tuple[float, object]] = {}
    for n, d in dist.items():
        if d < R.MIN_M:
            continue
        x, y = ctx.xy[n]
        sec = int((np.degrees(np.arctan2(y - sy, x - sx)) + 360) % 360 // (360 / RADIAL_SECTORS))
        if sec not in best or d > best[sec][0]:
            best[sec] = (d, n)
    return [n for _, n in sorted(best.values(), key=lambda t: -t[0])]


def _legs(g: nx.Graph, nodes: list) -> tuple[list, np.ndarray]:
    pairs = list(zip(nodes[:-1], nodes[1:], strict=True))
    return pairs, np.array([g[a][b]["length"] for a, b in pairs], float)


def _route_info(ctx: Context, nodes: list, kind: str, lp: pd.DataFrame, back: list | None = None,
                g: nx.Graph | None = None, max_any_bus: float | None = None,
                merge_directions: bool = False) -> dict | None:
    """路線の情報。往復は nodes = 行き、back = 帰り（無ければ行きの逆）。循環は nodes = 1 周。
    length_m は要項の「路線の長さ」（往復は行き・帰りの長い方、循環は 1 周）、cycle_m は 1 周で走る道のり。"""
    g = ctx.g if g is None else g
    out_m = back_m = None
    if kind == "loop":
        full = nodes
    else:
        back = list(reversed(nodes)) if back is None else back
        full = nodes + back[1:]
    pairs, lengths = _legs(g, full)
    if kind != "loop":
        out_m = float(lengths[:len(nodes) - 1].sum())
        back_m = float(lengths[len(nodes) - 1:].sum())
    length = float(lengths.sum()) if kind == "loop" else max(out_m, back_m)
    rs = [g[a][b]["routes"] for a, b in pairs]
    cp = R.copy_share(lengths, rs)                          # 上り・下りは別の路線（GTFS の route_id）
    cp_line = R.copy_share(lengths, R.to_lines(rs, line_of()))   # 上り・下りを 1 系統にまとめる
    if (cp_line if merge_directions else cp) > MAX_COPY or length > R.MAX_M + 1e-6:
        return None
    # 一方通行の逆を走る道のり（向きを持つ網 ctx.g で数える）。循環は逆を走る道のりの少ない向きに回る
    ww = R.wrong_way_m(ctx.g, full, lengths) if ctx.g.is_directed() else 0.0
    if kind == "loop" and ww > 0:
        rev = list(reversed(full))
        ww_rev = R.wrong_way_m(ctx.g, rev, lengths[::-1])
        if ww_rev < ww:
            full, nodes, lengths, ww = rev, rev, lengths[::-1], ww_rev
            pairs = list(zip(rev[:-1], rev[1:], strict=True))
    ov = R.overlap_share(lengths, np.array([g[a][b]["bus"] for a, b in pairs]))
    if max_any_bus is not None and ov > max_any_bus:
        return None
    pts = np.array([ctx.xy[n] for n in full])
    s_out = R.stops_along(np.array([ctx.xy[n] for n in nodes]))
    if kind == "loop" or back == list(reversed(nodes)):
        stops = s_out
    else:   # 帰りが別の道: 行きと帰りのそれぞれにバス停。道の向かい側（50 m 以内）は同じ停留所とする
        s_back = R.stops_along(np.array([ctx.xy[n] for n in back]))
        d, _ = cKDTree(s_out).query(s_back, k=1)
        stops = np.r_[s_out, s_back[d > STOP_DEDUP_M]]
    return {"kind": kind, "nodes": full, "length_m": length, "cycle_m": float(lengths.sum()),
            "out_m": out_m, "back_m": back_m, "copy": cp, "copy_line": cp_line, "wrong_way_m": ww,
            "overlap": ov,
            "stops": stops, "line": pts, "mask": R.covered(lp, stops)}


def plan_station(ctx: Context, st, s: Strategy, keep_candidates: bool = False) -> dict:
    """1 駅: 出発点、候補の路線（往復・循環）、選んだ路線。
    keep_candidates=True なら、選ぶ前の候補すべて（種類・長さ・カバーする人口のマスの全体での番号）と、
    駅ごとの貪欲法で選んだ候補の番号も返す（tsh.p4_optimality で最適解と比べるため）。"""
    sx, sy = DATA.to_utm([st.stop_lon], [st.stop_lat])[0]
    d, i = ctx.tree.query([sx, sy], k=1)
    out = {"station": st.stop_name, "stop_id": int(st.stop_id), "routes": []}
    if d > R.START_RADIUS_M:
        out["reason"] = f"使ってよい道が {R.START_RADIUS_M} m 以内に無い（最寄り {d:.0f} m）"
        return out
    origin = ctx.node_ids[i]
    g = _graph(ctx, s)
    out["depot_km"] = depot_km(ctx, sx, sy, s)
    near = (np.hypot(ctx.pop.x - sx, ctx.pop.y - sy) <= R.MAX_M + R.WALK_M).to_numpy()
    gidx = np.flatnonzero(near)                     # 駅のまわりの人口のマスの、全体での番号
    lp = ctx.pop[near].reset_index(drop=True)
    catchment = float(lp["pop"][np.hypot(lp.x - sx, lp.y - sy) <= CATCHMENT_M].sum())
    dist = nx.single_source_dijkstra_path_length(g, origin, cutoff=R.MAX_M, weight="length")
    back, _ = R.back_dist(g, origin, R.MAX_M)          # 駅へ戻れる節点だけ（一方通行で戻れない行き先は使わない）
    dist = {n: dd for n, dd in dist.items() if n in back}
    cand = [n for n, dd in dist.items() if dd >= R.MIN_M]
    if not cand:
        out["reason"] = f"使ってよい道で {R.MIN_M} m 以上先に行けない"
        return out
    radial = s.target_rule == "radial"
    targets = _radial_targets(ctx, dist, sx, sy) if radial else \
        _coverage_targets(ctx, cand, lp, s.n_targets, s.target_spacing_m)
    trips = [(p, b, "base") for p, b in R.candidate_round_trips(g, origin, targets=targets)]
    if not radial:
        trips += _extra_trips(ctx, g, origin, targets, s, [(p, b) for p, b, _ in trips])
    infos = [x | {"origin": o} for p, b, o in trips
             if (x := _route_info(ctx, p, "out-and-back", lp, back=b, g=g, max_any_bus=s.max_any_bus,
                                  merge_directions=s.copy_merge_directions))]
    if s.loops and not radial:
        base_loops = R.candidate_loops(g, origin, targets[:LOOP_TARGETS])
        loops = [(p, "base") for p in base_loops]
        if (s.loop_targets, s.loop_pairs) != (LOOP_TARGETS, LOOP_PAIRS):
            more = R.candidate_loops(g, origin, targets[:s.loop_targets], max_pairs=s.loop_pairs)
            loops += [(p, "d_loop") for p in CAND.dedupe(base_loops, more, key=tuple)]
        infos += [x | {"origin": o} for p, o in loops
                  if (x := _route_info(ctx, p, "loop", lp, g=g, max_any_bus=s.max_any_bus,
                                       merge_directions=s.copy_merge_directions))]
    if radial:
        chosen = list(range(len(infos) if R.MAX_ROUTES is None else min(R.MAX_ROUTES, len(infos))))
    elif s.select == "ilp":            # 駅ごとには絞らず、全候補を路線網の段（整数計画）に渡す
        chosen = list(range(len(infos)))
    else:
        chosen = R.greedy(lp, [x["mask"] for x in infos])
    if keep_candidates:
        out["candidates"] = [{"kind": x["kind"], "length_m": x["length_m"], "nodes": x["nodes"],
                              "cycle_m": x["cycle_m"], "origin": x.get("origin", "base"),
                              "gcov": gidx[x["mask"]].astype(np.int32)} for x in infos]
        out["chosen_idx"] = list(chosen)
    done = lp.served.to_numpy().copy()
    w = lp["pop"].to_numpy()
    for c in chosen:
        info = infos[c]
        info.update(new_pop=float(w[info["mask"] & ~done].sum()), pop_reached=float(w[info["mask"]].sum()),
                    catchment_pop=catchment, name=f"{st.stop_name} #{len(out['routes']) + 1}",
                    gcov=gidx[info["mask"]])
        done |= info["mask"]
        out["routes"].append(info)
    if not out["routes"]:
        out["reason"] = "既存の 1 路線をなぞらず、新しく人をカバーできる候補が無い"
    return out


def _extra_trips(ctx: Context, g: nx.Graph, origin, targets: list, s: Strategy, base: list) -> list:
    """候補を増やす方法 b・c の往復 (行き, 帰り, 方法)。base（今の往復）と同じものは除く。"""
    extra: list[tuple[list, list, str]] = []
    if s.via:
        extra += [(p, b, "b_via") for p, b in CAND.via_round_trips(
            g, origin, targets, max_pairs=s.via_max_pairs, max_detour=s.via_max_detour)]
    if s.pop_alphas:
        if ctx.edge_u is None:
            ctx.edge_u = CAND.edge_unserved(ctx.g, ctx.xy, ctx.pop)
        for a in s.pop_alphas:
            extra += [(p, b, f"c_pop{a:g}") for p, b in CAND.weighted_round_trips(g, origin, targets, ctx.edge_u, a)]
    keep = CAND.dedupe(base, [(p, b) for p, b, _ in extra], key=CAND.trip_key)
    tag = {CAND.trip_key((p, b)): o for p, b, o in reversed(extra)}   # 同じ道筋は先に作った方法の名前
    return [(p, b, tag[CAND.trip_key((p, b))]) for p, b in keep]


def cycle_minutes(kind: str, length_km: float, speed_kmh: float,
                  back_km: float | None = None) -> tuple[float, float]:
    """1 周の (分, km)。往復は行き（length_km）と帰り（back_km。無ければ行きと同じ）、循環は 1 周を 1 回。
    折り返しの待ちは駅の端で 5 分（往復は両端）。"""
    if kind == "loop":
        return length_km / speed_kmh * 60 + LAYOVER_MIN, length_km
    km = length_km + (length_km if back_km is None else back_km)
    return km / speed_kmh * 60 + 2 * LAYOVER_MIN, km


def _speed_model(ctx: Context):
    from . import p4_route_speed as RS
    if ctx.speed_model is None:
        ctx.speed_model = RS.build_model(ctx.g, ctx.xy)
    return ctx.speed_model


def _link_days(ctx: Context) -> pd.DataFrame:
    from . import p4_link_days as LD
    if ctx.link_days is None:
        ctx.link_days = LD.load()
    return ctx.link_days


def _local_ratio(ctx: Context, st) -> np.ndarray:
    from . import p4_route_speed as RS
    ctx.local_ratio = ctx.local_ratio if ctx.local_ratio is not None else {}
    if st.stop_name not in ctx.local_ratio:
        x, y = DATA.to_utm([st.stop_lon], [st.stop_lat])[0]
        ctx.local_ratio[st.stop_name] = RS.local_slow_ratio(_speed_model(ctx), _link_days(ctx), x, y, V.RADIUS_M)
    return ctx.local_ratio[st.stop_name]


def route_hours(ctx: Context, r: dict, speed: pd.Series, s: Strategy, st=None) -> pd.DataFrame:
    """路線の時間ごと（6〜21 時）の 1 周の時間（分）・走る時間・遅い日への余裕・GPS の当たった長さの割合。
    route_speed: 辺ごとの速さの和（tsh.p4_route_speed）。そうでなければ 1 周の道のり / 駅まわりの速さ。"""
    key = (tuple(r["nodes"]), r["kind"], r["cycle_m"], s.route_speed, s.speed_direction, s.speed_p85, s.oneway,
           None if st is None else st.stop_name)
    ctx.hours_cache = ctx.hours_cache if ctx.hours_cache is not None else {}
    if key not in ctx.hours_cache:
        ctx.hours_cache[key] = _route_hours(ctx, r, speed, s, st)
    return ctx.hours_cache[key]


def _route_hours(ctx: Context, r: dict, speed: pd.Series, s: Strategy, st=None) -> pd.DataFrame:
    from . import p4_route_speed as RS
    hours = np.arange(6, 22)
    v = speed.reindex(hours).to_numpy(float)
    lay = (1 if r["kind"] == "loop" else 2) * LAYOVER_MIN
    ratio, share = np.ones(24), np.zeros(24)
    if s.route_speed:
        g = _graph(ctx, s)
        pairs, lengths = _legs(g, r["nodes"])
        local = np.full(24, np.nan)
        local[hours] = 3.6 / v                                  # 1 m あたりの秒
        local = pd.Series(local).ffill().bfill().to_numpy()
        lr = _local_ratio(ctx, st) if s.speed_p85 != "off" else None
        rt = RS.route_time(_speed_model(ctx), pairs, lengths, local, s.speed_direction,
                           _link_days(ctx) if s.speed_p85 != "off" else None, lr)
        run = rt["run_min"][hours]
        share = rt["gps_share"]
        if s.speed_p85 != "off":
            ratio = rt["slow"]
    else:
        run = r["cycle_m"] / 1000 / v * 60
        if s.speed_p85 != "off":
            ratio = np.where(np.isnan(lr := _local_ratio(ctx, st)), 1.0, lr)
    extra = run * (ratio[hours] - 1.0)
    return pd.DataFrame({"hour": hours, "run_min": run, "cycle_min": run + extra + lay,
                         "buffer_min": extra if s.speed_p85 == "buffer" else 0.0,
                         "gps_share": share[hours]})


def route_rows(ctx: Context, p: dict, st, s: Strategy = Strategy()) -> list[dict]:
    speed = V.local_speed(ctx.links, st.stop_lat, st.stop_lon, fallback=ctx.city)
    rows = []
    for r in p["routes"]:
        share = r["new_pop"] / max(r["catchment_pop"], 1.0)
        hrs = route_hours(ctx, r, speed, s, st)
        for x in hrs.itertuples():
            h = int(x.hour)
            rows.append({"route": r["name"], "station": st.stop_name, "kind": r["kind"], "hour": h,
                         "length_km": r["length_m"] / 1000, "cycle_min": float(x.cycle_min),
                         "cycle_km": r["cycle_m"] / 1000, "run_min": float(x.run_min),
                         "buffer_min": float(x.buffer_min), "gps_share": float(x.gps_share),
                         "demand": FEEDER_SHARE * float(ctx.demand_h.loc[h, st.stop_id]) * share})
    return rows


def _select_network(ctx: Context, plans: list[dict], rows: pd.DataFrame, select: str = "greedy",
                    fixed: tuple[str, ...] = (), slack: float = 0.0,
                    time_limit: float = ILP_TIME_LIMIT_S) -> tuple[dict[str, float], dict]:
    """路線網全体で、まだカバーされていない人だけを数えながら、新しくカバーする人 ÷ 最低限（30 分間隔）の台数 の
    大きい路線から、最低限の運行が 500 台の BASE_SHARE に収まるまで入れる。
    返り値: (路線 → 新しくカバーする人, 整数計画の解き方の情報。貪欲法なら空)。
    （駅ごとに数えると、近い駅の路線が同じ人を二重に数え、重なりの多い路線を選んでしまう）"""
    cands, w, budget = network_candidates(ctx, plans, rows)
    if select == "fixed":
        return _select_fixed(cands, w, fixed), {}
    if select == "ilp" and slack > 0:
        info = {}
        gain = _select_ilp_riders(plans, rows, cands, w, budget, slack, time_limit=time_limit, info=info)
        return gain, info
    if select == "ilp":
        info: dict = {}
        gain = _select_ilp(cands, w, budget, time_limit=time_limit, info=info)
        return gain, info
    _, gain = F.select_routes_cover([c[:3] for c in cands], w, budget=budget)
    return gain, {}


def _select_ilp(cands: list, w: np.ndarray, budget: int, time_limit: float = ILP_TIME_LIMIT_S,
                info: dict | None = None) -> dict[str, float]:
    """予算つき最大被覆の整数計画（tsh.p4_optimality.solve_ilp、HiGHS）で、全候補から選ぶ（1 駅の本数の上限は
    R.MAX_ROUTES。この版は None = 上限なし）。
    駅ごとに先に 3 本へ絞ると、人の多い長い路線（台数が多い）ばかり残り、最適の 83% にとどまっていた
    （docs/p4_optimality.md）。返り値の「新しくカバーする人」は、単独でカバーする人の多い順に、まだ数えていない
    人だけを足していく（路線ごとの内訳を出すため。合計は整数計画の目的関数と同じ）。"""
    inst = OPT.Instance(w, [np.asarray(c[2]) for c in cands], np.array([c[1] for c in cands]),
                        np.array([c[3] for c in cands]), budget, R.MAX_ROUTES)
    res = OPT.solve_ilp(inst, time_limit=time_limit, mip_rel_gap=1e-4)
    if info is not None:     # 解く時間・最適性の証明（tsh.p4_candidates で報告する）
        info.update({k: res[k] for k in ("solve_s", "build_s", "optimal", "mip_gap", "upper_bound", "objective",
                                         "n_routes", "n_cells_aggregated")}, time_limit_s=time_limit)
    return _gain_in_order(cands, w, res["chosen"])


def _select_ilp_riders(plans: list[dict], rows: pd.DataFrame, cands: list, w: np.ndarray, budget: int,
                       slack: float, time_limit: float = ILP_TIME_LIMIT_S,
                       info: dict | None = None) -> dict[str, float]:
    """2 段の整数計画（tsh.p4_tradeoff.two_stage）: カバーの最大の (1 − slack) 以上を保ち、推定利用者を最大にする。
    時間の上限は各段 max(time_limit, tsh.p4_tradeoff.TWO_STAGE_TIME_LIMIT_S)。同じ問題の答えは使い回す
    （tsh.p4_tradeoff.two_stage_cached）。"""
    from . import p4_tradeoff as T
    t0 = time.perf_counter()
    inst = T.instance_from(w, cands, T.candidate_riders(plans, rows, cands), budget)
    t_riders = time.perf_counter() - t0
    limit = max(time_limit, T.TWO_STAGE_TIME_LIMIT_S)
    res = T.two_stage_cached(inst, slack, time_limit=limit, mip_rel_gap=1e-4)
    if info is not None:     # 2 段目の解き方（1 段目の最適値 C* と、2 段目の最適性）
        info.update({"mode": "two_stage", "slack": slack, "cover_max": res["cover_max"],
                     "cover_first_optimal": res.get("first_optimal"), "cover_first_gap": res.get("first_mip_gap"),
                     "cover": res["cover"], "riders_ilp": res["riders_ilp"], "riders_split": res["riders_split"],
                     "optimal": res["optimal"], "mip_gap": res["mip_gap"], "solve_s": res["solve_s"],
                     "first_solve_s": res.get("first_solve_s"), "candidate_riders_s": round(t_riders, 1),
                     "n_routes": len(res["chosen"]), "time_limit_s": limit,
                     "candidates_second_stage": res.get("candidates_second_stage"),
                     "second_stage_fallback": res.get("second_stage_fallback"), "cached": res.get("cached")})
    return _gain_in_order(cands, w, res["chosen"])


def _gain_in_order(cands: list, w: np.ndarray, chosen: list[int]) -> dict[str, float]:
    """選んだ路線の「新しくカバーする人」: 単独でカバーする人の多い順に、まだ数えていない人だけを足す。"""
    chosen = sorted(chosen, key=lambda r: -float(w[np.asarray(cands[r][2])].sum()))
    done = np.zeros(len(w), bool)
    gain = {}
    for r in chosen:
        idx = np.asarray(cands[r][2])
        gain[cands[r][0]] = float(w[idx[~done[idx]]].sum())
        done[idx] = True
    return gain


def _select_fixed(cands: list, w: np.ndarray, names: tuple[str, ...]) -> dict[str, float]:
    """名前で決め打ちした路線（Strategy.fixed_routes）。候補に無い名前があれば止める。"""
    pos = {c[0]: k for k, c in enumerate(cands)}
    missing = sorted(set(names) - set(pos))
    if missing:
        raise ValueError(f"候補に無い路線: {missing[:5]}")
    return _gain_in_order(cands, w, [pos[n] for n in names])


def _peak_buses(peak: pd.DataFrame, s: Strategy) -> pd.Series:
    if s.fleet_rule == "equal":     # 比較用: どの路線にも同じ台数（√(d C) をそろえる）
        peak = peak.assign(demand=1.0 / peak.cycle_min)
    return F.allocate_buses(peak, fleet=FLEET)


def _route_bands(rt: pd.DataFrame, r) -> tuple[list, list]:
    """路線の時間帯ごとの台数（同じ λ の平方根の法則）と需要。"""
    x = rt[rt.route == r.route]
    bands, dem = [], []
    for name, (h0, h1) in BANDS.items():
        b = x[(x.hour >= h0) & (x.hour < h1)]
        c, d = float(b.cycle_min.max()), float(b.demand.mean())
        # 時間帯の減らし方はどの方法でも同じ（比べるのは路線の間の配り方だけ）
        n = S.band_buses(r.buses, r.demand, r.cycle_min, d, c)
        bands.append(S.Band(name, h0 * 60, h1 * 60, int(n), c))
        dem.append(d)
    return bands, dem


def station_chargers(plans: list) -> int:
    """駅の端の充電器の数 = 時間帯ごとに、その駅の路線の充電器の和をとった最大
    （路線ごとの最大の和より少ないことがある）。"""
    by = [p.chargers_by_band for p in plans if p.chargers_by_band]
    return int(max((sum(x) for x in zip(*by, strict=True)), default=0)) if by else 0


def charger_allowance(needs: dict[str, int], cap: int) -> dict[str, int]:
    """駅の充電器 cap 基を路線に分ける。はじめは各路線が要る数とし、和が cap を超える間、いちばん多い路線から 1 基ずつ
    減らす（1 基は残す）。和が cap 以下なら、どの時間帯でも駅の充電器は cap 基以下になる。"""
    out = {k: max(int(v), 1) for k, v in needs.items()}
    while sum(out.values()) > cap:
        k = max(out, key=lambda q: (out[q], q))
        if out[k] <= 1:
            break
        out[k] -= 1
    return out


def peak_concurrent(plans: list) -> int:
    """駅の端で同時に充電しているバスの数の最大（路線の 1 台ずつの充電の時刻を重ねる）。終わりと始まりが
    同じ時刻なら、終わりを先に数える（同じ充電器を続けて使える）。"""
    ev = sorted([(e.end_min, -1) for p in plans for e in p.charge_events] +
                [(e.start_min, 1) for p in plans for e in p.charge_events])
    cur = top = 0
    for _, d in ev:
        cur += d
        top = max(top, cur)
    return top


def _share_station(names: list[str], inputs: dict, out: dict, cap: int) -> int:
    """路線の本数が充電器の上限より多い駅（カバー最大化の版）: 駅の端の cap 基を路線どうしで順番に使う。
    路線を充電器の多い順に 1 本ずつ決める。先に決めた路線の充電の時間を見て、空いている充電器だけを使う
    （tsh.p4_schedule の shared_busy。どの時刻も同時に充電するバスは cap 台以下）。路線ごとに発車のずらし
    （0 分〜いちばん短い運行間隔未満、1 分きざみ）を試し、電池が足りるもの → 残りの最小が大きいもの →
    ずらしの小さいもの を選ぶ。out を書きかえ、駅の同時に使う充電器の数の最大を返す。"""
    busy: list[tuple[float, float]] = []
    for n in sorted(names, key=lambda q: (-out[q].chargers, q)):
        hmin = min(b.cycle_min / max(b.buses, 1) for b in out[n].bands)
        best = None
        for phi in range(max(int(np.ceil(hmin - 1e-9)), 1)):
            p = _schedule_one(inputs[n], None, float(phi), busy, cap)
            key = (p.ok, round(p.min_km_left, 6), -phi)
            if best is None or key > best[0]:
                best = (key, p)
        out[n] = best[1]
        busy += [(e.start_min, e.end_min) for e in best[1].charge_events]
    return peak_concurrent([out[n] for n in names])


def _schedules(rt: pd.DataFrame, peak: pd.DataFrame, s: Strategy,
               depot: dict[str, float] | None = None) -> tuple[dict, dict[str, int]]:
    """路線ごとに、時間帯ごとの台数を決め、1 台ずつ電池を計算した時刻表。
    駅の端の充電器が s.charger_cap を超える駅は、路線ごとに使える充電器の数を決めて計算し直す。
    それでも超える駅（路線が上限より多い駅）は、充電器を路線どうしで順番に使う（_share_station）。
    返り値: (路線 → 時刻表, 順番に使う駅 → 同時に使う充電器の数の最大)。"""
    depot = depot or {}
    out, inputs, shared = {}, {}, {}
    for r in peak.itertuples():
        bands, dem = _route_bands(rt, r)
        x = rt[rt.route == r.route]
        inputs[r.route] = (float(x.cycle_km.iloc[0]), bands, int(r.buses), dem, depot.get(r.station, 0.0))
        out[r.route] = _schedule_one(inputs[r.route])
    if s.charger_cap is not None:
        for _, grp in peak.groupby("station"):
            names = grp.route.tolist()
            if station_chargers([out[n] for n in names]) <= s.charger_cap:
                continue
            allow = charger_allowance({n: out[n].chargers for n in names}, s.charger_cap)
            for n in names:
                out[n] = _schedule_one(inputs[n], allow[n])
            if station_chargers([out[n] for n in names]) > s.charger_cap:
                shared[grp.station.iloc[0]] = _share_station(names, inputs, out, s.charger_cap)
    return out, shared


def _schedule_one(inp: tuple, max_chargers: int | None = None, offset_min: float = 0.0,
                  shared_busy: list | None = None, shared_cap: int | None = None) -> S.RoutePlan:
    cycle_km, bands, buses, dem, dk = inp
    return S.schedule_route(cycle_km, bands, buses, station_charge_min=LAYOVER_MIN, band_demand=dem,
                            max_chargers=max_chargers, depot_km=dk, offset_min=offset_min,
                            shared_busy=shared_busy, shared_cap=shared_cap)


def station_table(net: dict, cap: int | None) -> pd.DataFrame:
    """駅の端ごとの充電器の数（上限をかける前・後）と台数・車庫との回送。充電器を路線どうしで順番に使う駅
    （net["shared_stations"]）の数は、同時に充電するバスの数の最大。"""
    shared = net.get("shared_stations", {})
    rows = []
    for p in net["plans"]:
        if not p["routes"]:
            continue
        names = [r["name"] for r in p["routes"]]
        sch = [net["sched"][n] for n in names]
        by = [sum(x) for x in zip(*[q.chargers_by_band for q in sch], strict=True)]
        n_ch = shared.get(p["station"], max(by))
        rows.append({"station": p["station"], "routes": len(names), "buses": sum(len(q.km_per_bus) for q in sch),
                     "chargers_needed_uncapped": net["chargers_uncapped"].get(p["station"], max(by)),
                     "chargers": n_ch, "charger_cap": cap, "within_cap": cap is None or n_ch <= cap,
                     "capped": any(q.max_chargers is not None for q in sch),
                     "shared_in_turn": p["station"] in shared,
                     "departure_offsets_min": ";".join(f"{q.offset_min:g}" for q in sch),
                     "depot_km_per_bus_day": round(p.get("depot_km", 0.0), 1),
                     **{f"chargers_{b}": v for b, v in zip(BANDS, by, strict=True)}})
    return pd.DataFrame(rows)


def candidate_pool(ctx: Context, s: Strategy) -> tuple[list, list[dict], pd.DataFrame]:
    """路線の候補すべて: (駅の行, 駅ごとの計画（候補の路線つき）, 候補の時間ごとの行)。本番の build と
    tsh.p4_tradeoff（曲線）が同じ候補を使うように、ここだけで作る。"""
    stations = list(candidate_stations(ctx, s).itertuples())
    plans = [plan_station(ctx, st, s) for st in stations]
    rows = pd.DataFrame([x for p, st in zip(plans, stations, strict=True) for x in route_rows(ctx, p, st, s)])
    return stations, plans, rows


def network_candidates(ctx: Context, plans: list[dict], rows: pd.DataFrame) -> tuple[list, np.ndarray, int]:
    """路線網の段（整数計画）に渡す (候補 = (名前, 最低限の台数, gcov, 駅の番号), マスの重み, 予算)。
    最低限の台数 = ⌈終日の 1 周の最大 / MAX_HEADWAY⌉（どの時間帯も 30 分以下。main は 18 時の 1 周で数えていたため、
    18 時より 1 周の長い時間帯で運行間隔が上限を超える路線があった。カバー最大化の版で直した）。"""
    peak = rows.groupby("route").cycle_min.max()
    w = ctx.pop["pop"].where(~ctx.pop.served, 0.0).to_numpy(float)
    cands = [(r["name"], int(np.ceil(peak[r["name"]] / F.MAX_HEADWAY)), r["gcov"], i)
             for i, p in enumerate(plans) for r in p["routes"]]
    return cands, w, int(FLEET * BASE_SHARE)


def build(ctx: Context, s: Strategy = Strategy()) -> dict:
    if s.oneway_6m != ctx.oneway_6m:
        raise ValueError(f"Strategy.oneway_6m={s.oneway_6m} だが道の網は oneway_6m={ctx.oneway_6m} で作られている"
                         "（load_context(oneway_6m=...) で作り直す）")
    stations, plans, rows = candidate_pool(ctx, s)
    use_ilp = s.select == "ilp" and s.target_rule != "radial"
    n_cand = {"total": sum(len(p["routes"]) for p in plans)}
    n_cand["by_origin"] = pd.Series([r.get("origin", "base") for p in plans for r in p["routes"]],
                                    dtype=object).value_counts().to_dict()
    mode = "fixed" if s.fixed_routes else ("ilp" if use_ilp else "greedy")
    gain, sel_info = _select_network(ctx, plans, rows, mode, s.fixed_routes, s.coverage_slack, s.ilp_time_limit)
    for p in plans:
        dropped = [r["name"] for r in p["routes"] if r["name"] not in gain]
        p["routes"] = sorted([r for r in p["routes"] if r["name"] in gain], key=lambda r: -gain[r["name"]])
        for k, r in enumerate(p["routes"], 1):
            r["new_pop"] = gain[r["name"]]          # 路線網全体で見た、この路線で新しくカバーする人
            r["name"] = f"{p['station']} #{k}"      # 選んだ路線だけで番号を振り直す
        if dropped and not p["routes"] and "reason" not in p:
            p["reason"] = "台数（500 台）に入らなかった（1 台あたりの新しくカバーする人が少ない）"
    # 利用者の見積もりは、路線網で数え直した新しくカバーする人で作り直す
    rt = pd.DataFrame([x for p, st in zip(plans, stations, strict=True) for x in route_rows(ctx, p, st, s)])
    rt["demand_pop"] = rt.demand            # 人口ベースの需要（待ち時間の定義①の重みにも使う）
    peak = rt[rt.hour == PEAK_HOUR].reset_index(drop=True)
    # 台数の下限は終日の 1 周の最大で決める（どの時間帯も MAX_HEADWAY 以下。tsh.p4_fleet.allocate_buses）
    peak["floor_cycle_min"] = rt.groupby("route").cycle_min.max().reindex(peak.route).to_numpy()
    peak["buses"] = _peak_buses(peak, s).to_numpy()
    iters = []
    if s.fleet_demand == "riders":
        rt, peak, iters = _fleet_by_riders(plans, rt, peak, s)
    depot = {p["station"]: p.get("depot_km", 0.0) for p in plans}
    # 上限をかける前の駅の充電器の数（報告用）
    free = _schedules(rt, peak, Strategy(charger_cap=None), depot)[0] if s.charger_cap is not None else None
    sched, shared = _schedules(rt, peak, s, depot)
    uncapped = {st: station_chargers([(free or sched)[n] for n in g.route])
                for st, g in peak.groupby("station")}
    net = {"strategy": s, "plans": plans, "rt": rt, "peak": peak, "sched": sched, "chargers_uncapped": uncapped,
           "fleet_iterations": iters, "n_candidates": n_cand["total"], "n_candidates_by_kind": n_cand["by_origin"],
           "select_info": sel_info, "shared_stations": shared,
           # 選ぶ前の候補すべての 18 時の 1 周の時間（所要時間の求め方を比べるため。名前は選ぶ前の番号）
           "candidates_peak": rows[rows.hour == PEAK_HOUR][["route", "station", "kind", "cycle_km", "cycle_min",
                                                             "run_min", "gps_share"]].reset_index(drop=True)}
    net["stations"] = station_table(net, s.charger_cap)
    # 最後の時刻表の運行間隔での利用者（どの方法でも数えて、待ち時間を同じ重みで比べる）
    net["riders"] = _riders(plans, rt, {n: list(v.bands) for n, v in sched.items()})
    return net


def _service(rt: pd.DataFrame, bands: dict[str, list]) -> tuple[pd.Series, pd.Series]:
    """路線ごとの、時間で重みをつけた平均の運行間隔（分）と平均の速さ（km/分、折り返しを除く）。
    時間帯の 1 周は時間帯で最も長い時（時刻表と同じ）。"""
    first = rt.drop_duplicates("route").set_index("route")
    hw, sp = {}, {}
    for name, bs in bands.items():
        hrs = np.array([(b.end_min - b.start_min) / 60 for b in bs])
        cyc = np.array([b.cycle_min for b in bs])
        # 折り返しの余裕（speed_p85 = buffer）は走る時間に入れない
        x = rt[rt.route == name]
        lay = (1 if first.kind[name] == "loop" else 2) * LAYOVER_MIN + np.array([band_recovery(x, b) for b in bs])
        hw[name] = float((hrs * cyc / np.maximum([b.buses for b in bs], 1)).sum() / hrs.sum())
        sp[name] = float((hrs * first.cycle_km[name] / np.maximum(cyc - lay, 1.0)).sum() / hrs.sum())
    return pd.Series(hw), pd.Series(sp)


def band_recovery(x: pd.DataFrame, b) -> float:
    """路線の時間帯 b の、遅い日への余裕（分。時間帯の中で最大。x は路線 1 本の rt）。余裕を使わない案は 0。"""
    if "buffer_min" not in x:
        return 0.0
    v = x[(x.hour >= b.start_min / 60) & (x.hour < b.end_min / 60)].buffer_min
    return float(v.max()) if len(v) else 0.0


def _riders(plans: list[dict], rt: pd.DataFrame, bands: dict[str, list]) -> pd.DataFrame:
    """路線ごとの 1 日の利用者（tsh.p4_riders）。bands: 路線 → 時間帯（台数と 1 周）。"""
    from . import p4_riders as RID
    routes = pd.DataFrame([{"route": r["name"], "station": p["station"], "kind": r["kind"],
                            "length_km": r["length_m"] / 1000} for p in plans for r in p["routes"]])
    if routes.empty:
        return pd.DataFrame(columns=["existing", "induced", "total"])
    stops = {r["name"]: np.asarray(r["stops"], float) for p in plans for r in p["routes"]}
    hw, sp = _service(rt, bands)
    return RID.daily_riders(routes, stops, hw, sp, walk_m=R.WALK_M)


def _fleet_by_riders(plans: list[dict], rt: pd.DataFrame, peak: pd.DataFrame,
                     s: Strategy) -> tuple[pd.DataFrame, pd.DataFrame, list[dict]]:
    """台数を推定利用者で配り直す。今の台数での運行間隔 → 利用者 → 平方根の法則 を、台数が変わらなくなるか
    FLEET_ITER 回まで繰り返す。時間ごとの形は人口ベースの需要の割り振り。
    返り値の iters は回ごとの利用者と変わった台数。"""
    prof = (rt.demand_pop / rt.groupby("route").demand_pop.transform("sum")).fillna(0.0).to_numpy()
    iters = []
    for k in range(1, FLEET_ITER + 1):
        riders = _riders(plans, rt, {r.route: _route_bands(rt, r)[0] for r in peak.itertuples()})
        rt = rt.assign(demand=riders.total.reindex(rt.route).fillna(0.0).to_numpy() * prof)
        dpk = rt[rt.hour == PEAK_HOUR].set_index("route").demand
        new = peak.assign(demand=dpk.reindex(peak.route).to_numpy())
        n = _peak_buses(new, s).to_numpy()
        changed = int(np.abs(n - peak.buses.to_numpy()).sum())
        iters.append({"iteration": k, "riders_total_before": round(float(riders.total.sum())),
                      "riders_induced_before": round(float(riders.induced.sum())),
                      "routes_changed": int((n != peak.buses.to_numpy()).sum()), "abs_bus_change": changed})
        peak = new.assign(buses=n)
        if changed == 0:
            break
    return rt, peak, iters


def metrics(ctx: Context, net: dict) -> dict:
    """カバー率（路線網全体で重ねて数える）と、需要で重みをつけた平均の待ち時間（運行間隔の半分）。"""
    pop = ctx.pop
    cover = np.zeros(len(pop), bool)
    allxy = np.c_[pop.x, pop.y]
    for p in net["plans"]:
        for r in p["routes"]:
            d, _ = cKDTree(r["stops"]).query(allxy, k=1)
            cover |= d <= R.WALK_M
    wsum = wait = 0.0
    for r in net["peak"].itertuples():
        sch = net["sched"][r.route]
        x = net["rt"][net["rt"].route == r.route]
        for b in sch.bands:
            d = float(x[(x.hour >= b.start_min / 60) & (x.hour < b.end_min / 60)].demand_pop.sum())
            wait += d * (b.cycle_min / max(b.buses, 1)) / 2
            wsum += d
    unserved = float(pop["pop"][~pop.served].sum())
    st = net["stations"]
    cap = net["strategy"].charger_cap
    ww = sum(r["wrong_way_m"] for p in net["plans"] for r in p["routes"])
    cyc = sum(r["cycle_m"] for p in net["plans"] for r in p["routes"])
    new = float(pop["pop"][cover & ~pop.served].sum())
    return {"strategy": net["strategy"].name, "stations_with_routes": sum(bool(p["routes"]) for p in net["plans"]),
            "routes": int(len(net["peak"])), "loops": int((net["peak"].kind == "loop").sum()),
            "buses_peak": int(net["peak"].buses.sum()),
            "people_within_400m_of_feeder_stop": round(float(pop["pop"][cover].sum())),
            "people_newly_served": round(new), "share_of_unserved_now_served_%": round(new / unserved * 100, 2),
            "mean_wait_min": round(wait / max(wsum, 1e-9), 2),
            "all_range_ok": all(v.ok for v in net["sched"].values()),
            "chargers_total": int(st.chargers.sum()) if len(st) else 0,
            "chargers_max_per_station": int(st.chargers.max()) if len(st) else 0,
            "chargers_total_uncapped": int(st.chargers_needed_uncapped.sum()) if len(st) else 0,
            "chargers_sum_of_route_peaks": int(sum(v.chargers for v in net["sched"].values())),
            "stations_over_charger_cap_before_capping": int((st.chargers_needed_uncapped > cap).sum())
            if len(st) and cap is not None else 0,
            "min_km_left_incl_depot": round(min(v.min_km_left for v in net["sched"].values()), 1),
            "route_km_driven_against_oneway_%": round(ww / max(cyc, 1e-9) * 100, 2),
            "routes_respecting_oneway": int(sum(r["wrong_way_m"] <= 1e-6 for p in net["plans"] for r in p["routes"])),
            **rider_metrics(net)}


def rider_metrics(net: dict) -> dict:
    """推定利用者（net["riders"]）での指標。待ち時間は 3 通り（定義①は metrics の mean_wait_min = 人口ベースの需要で
    重み）: ② 利用者で重み、③ 新しくカバーする人で重み（終日で同じ重み）。混み = 多い方の向きの 1 時間の乗車 ×
    運行間隔 / 60 ÷ 定員。乗客の少ない路線 = 1 日 LOW_RIDERS 人未満。最低限 = 終日 MAX_HEADWAY（30 分）間隔に要る台数。"""
    from . import p4_induced as IN
    from . import p4_ridership as RD
    from . import p4_riders as RID
    rid = net.get("riders")
    if rid is None or rid.empty:
        return {}
    rt, peak = net["rt"], net["peak"].set_index("route")
    new_pop = {r["name"]: r["new_pop"] for p in net["plans"] for r in p["routes"]}
    w_r = w_rs = w_p = w_ps = 0.0
    lf, rows = 0.0, []
    for name, sch in net["sched"].items():
        x = rt[rt.route == name].set_index("hour").demand_pop
        prof = x / x.sum() if x.sum() > 0 else x * 0
        tot = float(rid.total.get(name, 0.0))
        one_way = RID.hourly_one_way(tot, peak.station[name])
        for b in sch.bands:
            hw = b.cycle_min / max(b.buses, 1)
            hrs = [h for h in prof.index if b.start_min / 60 <= h < b.end_min / 60]
            share = float(prof.reindex(hrs).sum())
            w_r += tot * share * hw / 2
            w_rs += tot * share
            span = (b.end_min - b.start_min) / 60
            w_p += new_pop.get(name, 0.0) * span * hw / 2
            w_ps += new_pop.get(name, 0.0) * span
            lf = max(lf, float(one_way.reindex(hrs).fillna(0.0).max()) * hw / 60 / RD.BUS_CAPACITY if hrs else 0.0)
        floor = int(np.ceil(max(b.cycle_min for b in sch.bands) / F.MAX_HEADWAY))
        rows.append((tot, int(peak.buses[name]), floor))
    tot_, bus_, floor_ = (np.array(v, float) for v in zip(*rows, strict=True))
    low = tot_ < IN.LOW_RIDERS
    fl = np.minimum(floor_, bus_)
    buses = float(bus_.sum())
    return {"riders_daily_existing": round(float(rid.existing.sum())),
            "riders_daily_induced_mid": round(float(rid.induced.sum())),
            "riders_daily_total_mid": round(float(rid.total.sum())),
            "riders_per_bus_mid": round(float(rid.total.sum()) / max(buses, 1), 1),
            "mean_wait_riders_min": round(w_r / max(w_rs, 1e-9), 2),
            "mean_wait_newly_served_min": round(w_p / max(w_ps, 1e-9), 2),
            "max_peak_load_factor": round(lf, 3),
            "floor_buses": int(fl.sum()), "demand_buses": int(buses - fl.sum()),
            f"routes_under_{IN.LOW_RIDERS}_riders": int(low.sum()),
            "buses_on_low_rider_routes": int(bus_[low].sum()),
            "low_rider_routes_at_floor": int((bus_[low] <= floor_[low]).sum()),
            "fleet_demand": net["strategy"].fleet_demand,
            "fleet_iterations": net.get("fleet_iterations", [])}
