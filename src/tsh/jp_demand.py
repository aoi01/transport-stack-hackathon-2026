"""日本版（横浜市）: 人口から、駅へ向かう人の数（需要）と、フィーダー EV バスの利用者を推定する（v2）。

デリー版（tsh.p4_ridership・tsh.p4_induced）の考え方を、日本の公開の統計に置き換えたもの。

■ 式（節点 i = 歩く道の節点。人口は 250 m メッシュから配ったもの）
1. 発生の重み G_i = Σ_年齢 a 人口_ia × 外出率_a × 外出した人のトリップ数_a
   （第 6 回東京都市圏パーソントリップ調査（2018 年）の横浜市の公表資料の図 3・図 5 をグラフから読んだ値。GEN_RATE）
2. 駅までの道のり d_i（坂あり = 登りを Tobler の歩く速さで長く数えた「平地に直した道のり」）と、いちばん近い駅 s(i)
3. 距離による減衰 g(d) = exp(−d / λ)。λ は駅の乗降客数（S12）と、駅の圏域の G の距離の分布から推定する
   （tsh.p4_induced.fit_decay と同じ: log u_s = log a + log(Σ_b G_sb g_b / G_s) + κ × 横浜駅からの km、
   u_s = 家の側の乗降 / G_s。市の平均の 3 倍で頭打ち）。λ の幅は駅を選び直すブートストラップの 10・50・90 パーセンタイル。
4. 家の側の鉄道の利用 U_i = ρ_s × G_i × g(d_i)、ρ_s = H_s / Σ_{i∈s} G_i g(d_i)
   H_s = HOME_SHARE × 乗降客数_s（頭打ち後）。駅ごとに合計を乗降客数に合わせる（二重制約に近い補正）。
5. フィーダーに乗る人（乗りかえ）: 新しい停留所まで歩いて walk_m 以内、既存のバス停まで walk_m より遠い節点のうち、
   いちばん近い駅がその路線の駅の人と、別の駅の人でも「このバスで路線の駅へ行く方が、いちばん近い駅まで歩くより早い」人
   （時間 = 停留所まで歩く + 運行間隔の半分の待ち + 乗車。重みをつけないふつうの分）で
     R_i = U_i × min(1, k × b(d_i))
   低いケースだけ、いちばん近い駅がその路線の駅の人にも「バスの方が早い」を求める（下限）。
   b(d) = 首都圏の「自宅から駅までの距離帯別の端末手段」のバスの割合（国交省、2010 年大都市交通センサスの分析、
   図Ⅳ-7-2 をグラフから読んだ値。BUS_SHARE）。k はケースの倍率（low 0.75・mid 1.0・high 1.25）。
6. 新しく増える利用（誘発）: ΔR_i = ρ_s × G_i × max(g(d_eff) − g(d_i), 0)。d_eff = フィーダーの一般化した時間を、
   歩いて同じ重さになる道のりに直したもの（tsh.p4_induced.effective_distance と同じ。重みは英国運輸省 TAG M3.2）。
7. 時間帯: パーソントリップ調査の出発時刻別のトリップ数（図 16。全目的）を 6〜22 時で割合にし、駅へ向かう向きの
   割合（DIR_TO_STATION。仮定）をかける。
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd
from scipy.sparse.csgraph import dijkstra

from . import p4_induced as IN

# ---------------------------------------------------------------- 出典つきの定数

PT_YOKOHAMA = ("横浜市「平成30年 第6回東京都市圏パーソントリップ調査 集計結果の概要」（2021年9月14日）",
               "https://www.city.yokohama.lg.jp/kurashi/machizukuri-kankyo/kotsu/toshikotsu/PT.files/0006_20210914.pdf")
MLIT_TERMINAL = ("国土交通省「平成22年 大都市交通センサス 分析調査報告書」7. 鉄道端末交通手段の利用状況の分析（p.279〜）",
                 "https://www.mlit.go.jp/common/001001530.pdf")
KANAGAWA_PT = ("神奈川県「かながわ交通計画」第2章 交通の状況（2018年PTの県内の値）",
               "https://www.pref.kanagawa.jp/documents/11235/kotsukeikaku_02.pdf")

# 1 人 1 日あたりの発生（外出率 × 外出した人のトリップ数）。PT 2018 の図 3（年齢別外出率）と図 5（年齢別の
# 1 人 1 日のトリップ数）の 2018 年の線を 5 歳階級ごとに読み、国勢調査の年齢区分にまとめた（階級の単純平均）。
# 全体は 外出率 76.6% × 2.61 = 2.00（資料の本文の数字）。グラフからの読み取りなので ±0.05 程度の誤差がある。
GEN_RATE = {"0_14": 0.965 * 2.52, "15_64": 0.824 * 2.675, "65_74": 0.673 * 2.805, "75p": 0.493 * 2.66}
GEN_TOTAL_TEXT = 0.766 * 2.61

# 首都圏・通勤定期券の利用者の、自宅から利用駅までの距離帯（0.5 km 刻み）ごとの端末手段の割合（図Ⅳ-7-2 を読んだ値）
BAND_KM = np.array([0.0, 0.5, 1.0, 1.5, 2.0, 2.5, 3.0, 3.5, 4.0, 4.5, 5.0])
BUS_SHARE = np.array([0.01, 0.015, 0.06, 0.19, 0.31, 0.415, 0.45, 0.46, 0.51, 0.49, 0.44])
WALK_SHARE = np.array([0.96, 0.90, 0.69, 0.41, 0.25, 0.15, 0.09, 0.09, 0.06, 0.04, 0.03])
# 同じ報告書の図Ⅳ-7-1: 距離帯ごとの利用者（千人/日・片道。グラフを読んだ値）。推定した減衰の確かめに使う
USERS_BY_BAND = np.array([870, 1770, 1250, 680, 345, 200, 130, 80, 55, 40, 100], float)

# PT 2018 図 16: 出発時刻別のトリップ数（万トリップ、2018 年の線を読んだ値）。運行時間 6〜21 時台
HOURS = np.arange(6, 22)
TRIPS_BY_HOUR = np.array([310, 880, 690, 380, 345, 345, 310, 310, 370, 480, 505, 640, 575, 345, 245, 175], float)
# 駅へ向かう向きの割合（仮定）: 朝は家 → 駅、夕方は駅 → 家が多い
DIR_TO_STATION = np.array([0.85, 0.85, 0.80, 0.60, 0.50, 0.50, 0.50, 0.50, 0.50, 0.45, 0.35, 0.25, 0.25, 0.25,
                           0.30, 0.30])

HOME_SHARE = 0.5          # 乗降客数のうち、駅のまわりに住む人の「家の側」の分（1 往復は家の側で 2、行き先の側で 2）
RATE_CAP = 3.0            # 住民の重み 1 あたりの利用の上限（市の平均の何倍か。横浜駅など乗りかえの多い駅を抑える）
BAND_M = 250.0
MAX_STATION_M = 5000.0    # これより駅から遠い節点は数えない
WALK_M_PER_MIN = 75.0     # 歩く速さ 4.5 km/h（平地。坂は道のりの側で長くしてある）
CBD_NAME = "横浜"


@dataclass(frozen=True)
class Case:
    name: str
    lam_q: int            # λ のパーセンタイル（大きい λ = 減衰がゆるい = 遠くの人も駅を使う）
    k_bus: float          # バスの割合 b(d) にかける倍率
    tag: IN.Scenario      # 一般化した時間の重み（TAG M3.2）
    gate: bool            # True: バスで駅へ行く時間（ふつうの分）が歩くより短い人だけ乗る（いちばん厳しい数え方）


# 中央・高いケースは、同じ距離の人がバスを使う割合 b(d)（バスがある所での実際の行動）をそのまま当てる。
# 低いケースは、それに加えて「フィーダーが歩くより早い（ふつうの分で）」人だけに絞る（下限）。
# 2026-12-12 まで低いケースは TAG の重み（待ち 2.5 倍・乗車の抵抗 10 分）で比べていて、ほぼ全員が「歩く方が早い」になり
# 27 路線中 26 路線が 0 人だった。b(d) はすでに「歩くかバスか」の実際の選び方を表すので、重みを二重にかけないようにした。
CASES = (Case("low", 90, 0.75, IN.SCENARIOS[0], True),
         Case("mid", 50, 1.00, IN.SCENARIOS[1], False),
         Case("high", 10, 1.25, IN.SCENARIOS[2], False))


# ---------------------------------------------------------------- 計算（データを読まない。テストする）

def gen_rate_by_mesh(mesh: pd.DataFrame) -> np.ndarray:
    """メッシュごとの 1 人あたりの発生（年齢構成で重みをつけた GEN_RATE）。年齢の列が無い・人口 0 なら全体の値。"""
    need = {"age0_14", "age15_64", "age65p", "age75p"}
    if not need <= set(mesh.columns):
        return np.full(len(mesh), GEN_TOTAL_TEXT)
    a0, a1 = mesh["age0_14"].to_numpy(float), mesh["age15_64"].to_numpy(float)
    a65, a75 = mesh["age65p"].to_numpy(float), mesh["age75p"].to_numpy(float)
    a6574 = np.maximum(a65 - a75, 0.0)
    tot = a0 + a1 + a65
    g = (a0 * GEN_RATE["0_14"] + a1 * GEN_RATE["15_64"] + a6574 * GEN_RATE["65_74"] + a75 * GEN_RATE["75p"])
    with np.errstate(invalid="ignore", divide="ignore"):
        r = g / tot
    return np.where(tot > 0, r, GEN_TOTAL_TEXT)


def bus_share(d_m: np.ndarray, k: float = 1.0) -> np.ndarray:
    """駅までの道のり d（m）のときにバスで駅へ行く人の割合 b(d)（距離帯の中央で線形に補間）× k、1 で頭打ち。"""
    mid = (BAND_KM + 0.25) * 1000
    return np.minimum(1.0, k * np.interp(np.asarray(d_m, float), mid, BUS_SHARE))


def hourly_share() -> np.ndarray:
    return TRIPS_BY_HOUR / TRIPS_BY_HOUR.sum()


def directional(daily: float) -> tuple[np.ndarray, np.ndarray]:
    """1 日の乗車 daily を、時間帯ごとの（駅へ, 駅から）の乗車に分ける。"""
    h = daily * hourly_share()
    return h * DIR_TO_STATION, h * (1 - DIR_TO_STATION)


def station_rho(home: np.ndarray, eff: np.ndarray, cap: float = RATE_CAP) -> np.ndarray:
    """駅ごとの ρ_s = H_s / E_s（E_s = Σ G g）。市の平均の cap 倍で頭打ち。E_s = 0 の駅は 0。"""
    home = np.asarray(home, float)
    eff = np.asarray(eff, float)
    mean = home.sum() / max(eff.sum(), 1e-9)
    with np.errstate(invalid="ignore", divide="ignore"):
        rho = np.where(eff > 0, home / eff, 0.0)
    return np.minimum(rho, cap * mean)


def walk_gen_min(d_station_m: np.ndarray, tag: IN.Scenario) -> np.ndarray:
    """駅まで歩く一般化した時間（乗車中の分ぶん）。"""
    return tag.w_walk * np.asarray(d_station_m, float) / WALK_M_PER_MIN


def feeder_gen_min(d_stop_m: np.ndarray, headway_min: float, ivt_min: np.ndarray, tag: IN.Scenario) -> np.ndarray:
    """フィーダーで駅へ行く一般化した時間 = 歩き（停留所まで）+ 待ち（運行間隔の半分）+ 乗車 + 乗車の抵抗。"""
    return (tag.w_walk * np.asarray(d_stop_m, float) / WALK_M_PER_MIN + tag.w_wait * headway_min / 2
            + tag.w_ivt * np.asarray(ivt_min, float) + tag.boarding_min)


def induced(rho: np.ndarray, G: np.ndarray, d_now: np.ndarray, t_feed: np.ndarray, tag: IN.Scenario,
            lam: float) -> np.ndarray:
    """新しく増える鉄道の利用（家の側の乗降。全部フィーダーで駅へ来る）。"""
    d_eff = np.asarray(t_feed, float) * WALK_M_PER_MIN / tag.w_walk
    return rho * G * np.maximum(IN.decay(d_eff, lam) - IN.decay(d_now, lam), 0.0)


# ---------------------------------------------------------------- データを使う部分

@dataclass
class Demand:
    G: np.ndarray             # 節点ごとの発生の重み（トリップ/日）
    station: np.ndarray       # いちばん近い駅（−1 = 5 km より遠い）
    d_station: np.ndarray     # 駅までの道のり（坂あり、m）
    d_station_flat: np.ndarray
    lam: dict                 # ケース → λ
    rho: dict                 # ケース → 駅ごとの ρ
    U: dict                   # ケース → 節点ごとの家の側の鉄道の利用
    fit: dict                 # 推定の記録
    check: dict               # 確かめ（PT との突き合わせ・距離の分布）


def nearest_station(walk, mats: dict, st: pd.DataFrame) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """歩く網での、いちばん近い駅・駅までの道のり（坂あり = 行き帰りの遠い方、平地）、駅の節点。"""
    from .jp_access import stops_xy
    sx, sy = stops_xy(st)
    node, _ = walk.snap(sx, sy)
    a, _, src = dijkstra(mats["slope"], indices=node, min_only=True, return_predecessors=True,
                         limit=MAX_STATION_M * 2)
    b = dijkstra(mats["slope_t"], indices=node, min_only=True, limit=MAX_STATION_M * 2)
    f = dijkstra(mats["flat"], indices=node, min_only=True, limit=MAX_STATION_M * 2)
    which = {int(n): i for i, n in enumerate(node)}       # 同じ節点に 2 駅なら後の駅（まれ）
    s = np.array([which.get(int(x), -1) for x in src])
    d = np.maximum(a, b)
    s[~np.isfinite(d) | (d > MAX_STATION_M)] = -1
    return s, d, f, node


def build(walk, mats: dict, st: pd.DataFrame, mesh: pd.DataFrame, pop: np.ndarray, mesh_of: np.ndarray,
          n_boot: int = 200) -> Demand:
    rate = gen_rate_by_mesh(mesh)
    G = pop * np.where(mesh_of >= 0, rate[np.maximum(mesh_of, 0)], GEN_TOTAL_TEXT)
    s, d, dflat, _ = nearest_station(walk, mats, st)
    n_st = len(st)
    D_home = HOME_SHARE * st["riders"].to_numpy(float)
    P, mid = IN.band_population(s, np.nan_to_num(d, nan=1e12), G, n_st, BAND_M, MAX_STATION_M)
    from .jp_access import stops_xy
    sx, sy = stops_xy(st)
    cbd = st.index[st["name"] == CBD_NAME]
    c0 = int(cbd[0]) if len(cbd) else int(np.argmax(st["riders"].to_numpy()))
    cov = np.hypot(sx - sx[c0], sy - sy[c0]) / 1000
    best = IN.fit_decay(P, D_home, mid, cov, cap=RATE_CAP)
    boot = IN.bootstrap_lambda(P, D_home, mid, cov, n=n_boot)
    lam = {c.name: float(np.percentile(boot, c.lam_q)) for c in CASES}
    ok = s >= 0
    rho, U = {}, {}
    for c in CASES:
        g = np.where(ok, IN.decay(np.nan_to_num(d, nan=1e12), lam[c.name]), 0.0)
        E = np.bincount(s[ok], weights=(G * g)[ok], minlength=n_st)
        r = station_rho(D_home, E)
        rho[c.name] = r
        U[c.name] = np.where(ok, r[np.maximum(s, 0)] * G * g, 0.0)
    fit = {"lam_best": best["lam"], "beta": best["beta"], "n_stations_fit": best["n"],
           "lam_p10_p50_p90": [round(float(np.percentile(boot, q))) for q in (10, 50, 90)],
           "lam_by_case": {k: round(v) for k, v in lam.items()}, "n_boot": n_boot, "cbd": st.loc[c0, "name"]}
    check = _checks(G, U["mid"], d, s, st, D_home, rho["mid"])
    return Demand(G, s, d, dflat, lam, rho, U, fit, check)


def _checks(G, U, d, s, st, D_home, rho) -> dict:
    """推定の確かめ: (1) 横浜市の住民の発生の合計と PT の値、(2) 家の側の鉄道の利用の合計と乗降客数、
    (3) 家から駅までの距離の分布と国交省の図Ⅳ-7-1。"""
    ok = s >= 0
    edges = np.r_[BAND_KM * 1000, np.inf]
    pred = np.array([U[ok & (d >= edges[k]) & (d < edges[k + 1])].sum() for k in range(len(BAND_KM))])
    pred_share = pred / max(pred.sum(), 1e-9)
    obs_share = USERS_BY_BAND / USERS_BY_BAND.sum()
    capped = np.bincount(s[ok], weights=U[ok], minlength=len(st))
    return {
        "gen_total": round(float(G.sum())),
        "gen_per_person": None,
        "home_rail_uses_model": round(float(U.sum())),
        "home_rail_uses_s12": round(float(D_home.sum())),
        "share_kept_after_cap": round(float(U.sum() / max(D_home.sum(), 1)), 3),
        "stations_capped": int((capped < D_home * 0.999).sum()),
        "distance_share_model": [round(float(x), 3) for x in pred_share],
        "distance_share_mlit": [round(float(x), 3) for x in obs_share],
        "distance_bands_km": BAND_KM.tolist(),
        "rail_share_kanagawa_2018": 0.313,
    }


# ---------------------------------------------------------------- 路線ごとの利用者

def bus_minutes(d_stop_m: np.ndarray, headway_min: float, ivt_min: np.ndarray) -> np.ndarray:
    """フィーダーで駅へ行く時間（重みをつけない、ふつうの分）= 停留所まで歩く + 待ち（運行間隔の半分）+ 乗車。"""
    return np.asarray(d_stop_m, float) / WALK_M_PER_MIN + headway_min / 2 + np.asarray(ivt_min, float)


def route_riders(cov_nodes: np.ndarray, cov_d: np.ndarray, cov_ivt_min: np.ndarray, station: int, headway_min: float,
                 dem: Demand, far: np.ndarray, case: Case) -> dict:
    """1 路線の利用者（家の側の鉄道の利用のうちフィーダーに乗る分）。cov_* は停留所から walk_m 以内の節点・
    停留所までの道のり・その停留所から駅までの乗車の分。far = 既存のバス停から walk_m より遠いか（節点ごと）。

    数える人（どれも far で、駅から 5 km 以内）:
      (a) いちばん近い駅がこの路線の駅の人
      (b) いちばん近い駅は別の駅だが、このバスで路線の駅へ行く時間（bus_minutes）が、いちばん近い駅まで歩く時間
          （道のり ÷ 75 m/分）より短い人。駅どうしが近い所（綱島と新綱島など）や、路線が隣の駅の圏域を通る所の人。
          2026-12-12 まで (b) を数えていなかった（新しくカバーする人の半分以上を 0 人と数えていた）。
      低いケース（gate）は (a) の人にも「バスの方が早い」を求める（重みをつけない時間で比べる）。
    乗る割合は b(d) × ケースの倍率。d = いちばん近い駅までの道のり（バスに乗れば歩かずに済む道のり）。
    返り値: 節点・乗りかえ・誘発・(b) の人か（節点ごと）。"""
    k = np.asarray(cov_nodes, int)
    s_near = dem.station[k]
    ok = (s_near >= 0) & np.asarray(far, bool)[k]
    d_now = np.nan_to_num(dem.d_station[k], nan=0.0, posinf=0.0)
    faster = bus_minutes(cov_d, headway_min, cov_ivt_min) < d_now / WALK_M_PER_MIN
    same = ok & (s_near == station)
    other = ok & (s_near != station) & faster
    good = (same | other) & faster if case.gate else (same | other)
    U = dem.U[case.name][k]
    shift = np.where(good, U * bus_share(d_now, case.k_bus), 0.0)
    rho = dem.rho[case.name][np.maximum(s_near, 0)]
    t_feed = feeder_gen_min(cov_d, headway_min, cov_ivt_min, case.tag)
    ind = np.where(good, induced(rho, dem.G[k], d_now, t_feed, case.tag, dem.lam[case.name]), 0.0)
    return {"nodes": k[good], "shift": shift[good], "induced": ind[good], "other": other[good]}
