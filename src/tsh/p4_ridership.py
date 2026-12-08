"""問題4: フィーダー路線ごとの 1 日の利用者数の見積もりと、駅の需要のうちフィーダーが届く割合
（python -m tsh.p4_ridership で results/p4/ridership に書き出す。報告だけで、路線の選び方や台数の配り方は変えない）。

需要は固定とみなす（AMA で合意。新しい路線で地下鉄の利用は増えない）。新しくバス停から 400 m 以内になった人が
今している地下鉄の利用のうち、駅まで歩かない人の分を、フィーダーがどれだけ受け持つかを数える。

  1. 駅 s の住民 1 人あたりの「家の側」の利用（入場 + 出場 / 日）
       u_s = HOME_SHARE × min(D_s / P_s, RATE_CAP × ΣD / ΣP)
     D_s = 平日の入場 + 出場（DMRC）、P_s = s がいちばん近い駅で、s から 3.5 km 以内に住む人（WorldPop 2025）。
     家から出て家に帰る 1 往復は、家の側の駅で入場 1 + 出場 1、行き先の駅で 2 を数えるので HOME_SHARE = 0.5。
     住む人の割に利用が多い駅（ニューデリー、ラジーヴ・チョウクなど行き先・乗り換えの駅）は、市の平均の
     RATE_CAP 倍で頭打ちにする（そこでの利用の多くは住む人のものではない）。
  2. 駅まで歩く割合 p_walk(d): d ≤ 500 m は全員歩き、そこから d0 まで直線で減り、d0 より遠いと歩かない。
     d0 は、デリーの駅の圏域に住む人で平均した歩く割合が調査の 43.9%（Goel & Tiwari）になるように決める。
  3. 路線 r の 1 日の乗車
       R_r = Σ_c pop_c × w_rc × u_s × (1 − p_walk(d_c)) × φ × 1[d_cs ≤ d_c + DETOUR_M] × S_s
     c は路線のバス停から 400 m 以内で、既存のバス停から 400 m より遠い 100 m のマス。w_rc = 1 / (c をカバーする
     路線の数)。d_c = c からいちばん近い駅、d_cs = c から路線の駅までの直線距離（路線の駅がいちばん近い駅より
     1 km 以上遠ければ使わない）。S_s = 運行時間（6〜22 時）の入場 + 出場の割合。
     φ = 歩かない人のうちバスで駅に来る割合 = 11.2% / (1 − 43.9%) ≈ 0.20（Goel & Tiwari）。
  4. 時間帯: 時 h の駅へ向かう乗車 ∝ 入場_s(h)、駅から帰る乗車 ∝ 出場_s(h)。
     1 便の最も混む区間（駅の端）の乗客 = 片方向の 1 時間の乗車 × 運行間隔 / 60。

平方根の法則の需要 d_r(h) = α × 入場 + 出場 × 新しくカバーする人 / 3.5 km 圏の人（α = 15%）と同じ形で、
α を HOME_SHARE × φ ≈ 0.10 に置きかえ、圏域を重ならないように分け、歩ける人を除いたもの。
"""
from __future__ import annotations

import json
import sys

import numpy as np
import pandas as pd
from scipy.spatial import cKDTree

from . import common as C
from . import p4_fleet as F

RESULTS = C.RESULTS / "p4"
OUT = RESULTS / "ridership"
# 前の置き場（p4/）は読むだけ。カバー最大化の版が新しく書くキャッシュは p4_maxcov_oneway/ へ
MAXCOV = C.PROCESSED / "p4_maxcov_oneway"
CACHE = C.PROCESSED / "p4" / "ridership"
STATION_TABLE = MAXCOV / "station_table.parquet" if (MAXCOV / "station_table.parquet").exists() else     C.PROCESSED / "p4" / "station_table.parquet"
POP = MAXCOV / "pop_delhi.parquet" if (MAXCOV / "pop_delhi.parquet").exists() else     C.PROCESSED / "p4" / "pop_delhi.parquet"

WALK_M = 400                # バス停まで歩く距離（tsh.p4_routes.WALK_M と同じ）
CATCHMENT_M = 3500          # 駅の圏域（tsh.p4_plan.CATCHMENT_M と同じ）
MIN_DEMAND = 1              # 候補の駅（tsh.p4_stations.MIN_DEMAND と同じ。この版は需要 > 0。main は 20_000）
SERVICE_HOURS = range(6, 22)
HOME_SHARE = 0.5            # 駅の入場 + 出場のうち、その駅のまわりに住む人の分（1 往復は両端で 2 ずつ）
RATE_CAP = 3.0              # 住民 1 人あたりの利用の上限（市の平均の何倍か）
WALK_SHARE = 0.439          # 地下鉄の駅まで歩く人の割合（Goel & Tiwari 2014/2016、デリー首都圏の乗客調査）
BUS_ACCESS_SHARE = 0.112    # 地下鉄の駅までバスで来る人の割合（同上）
FEEDER_CAPTURE = BUS_ACCESS_SHARE / (1 - WALK_SHARE)   # 歩かない人のうちバスに乗る割合 ≈ 0.20
CAPTURE_RANGE = (BUS_ACCESS_SHARE, 0.3475)              # 感度: 全体のバスの割合 〜 E リキシャの割合（2021 年の調査）
WALK_ALL_M = 500            # ここまでは全員が駅まで歩く
DETOUR_M = 1000             # 路線の駅が、いちばん近い駅よりこれ以上遠ければ使わない
ALPHA_PLAN = 0.15           # 計画の需要の α（tsh.p4_plan.FEEDER_SHARE と同じ。比べるため）
BUS_CAPACITY = 63           # 12 m の低床電気バス（Switch EiV12、DTC）: 座席 39 + 立ち 24
LOW_LOAD = 0.3              # 混む時間帯でも定員の 30% 未満なら、本数が多すぎる
HIGH_LOAD = 1.0             # 定員を超えたら、本数が少なすぎる


# ---------- 計算（データを読まない部分。テストする）----------

def station_rates(demand: pd.Series, catchment_pop: pd.Series, home_share: float = HOME_SHARE,
                  cap: float | None = RATE_CAP) -> pd.Series:
    """駅の住民 1 人あたりの、家の側の入場 + 出場 / 日。u_s = home_share × min(D_s / P_s, cap × ΣD / ΣP)。
    圏域に人がいなければ 0。cap = None なら頭打ちにしない。"""
    p = catchment_pop.reindex(demand.index).fillna(0.0)
    r = (demand / p.where(p > 0)).fillna(0.0)
    if cap is not None and p.sum() > 0:
        r = r.clip(upper=cap * float(demand[p > 0].sum() / p.sum()))
    return home_share * r


def walk_prob(d: np.ndarray, d0: float, d_all: float = WALK_ALL_M) -> np.ndarray:
    """駅まで歩く割合: d ≤ d_all で 1、d0 で 0 まで直線で下がる。"""
    if d0 <= d_all:
        return (np.asarray(d) <= d_all).astype(float)
    return np.clip((d0 - np.asarray(d, float)) / (d0 - d_all), 0.0, 1.0)


def calibrate_walk(d: np.ndarray, pop: np.ndarray, walk_share: float = WALK_SHARE,
                   d_all: float = WALK_ALL_M, hi: float = 10_000.0) -> float:
    """人口で平均した歩く割合が walk_share になる d0（二分法）。歩く割合は d0 について増える。"""
    w = np.asarray(pop, float)
    share = lambda d0: float((walk_prob(d, d0, d_all) * w).sum() / w.sum())  # noqa: E731
    if share(d_all) >= walk_share:
        return d_all
    lo = d_all
    for _ in range(60):
        mid = (lo + hi) / 2
        lo, hi = (mid, hi) if share(mid) < walk_share else (lo, mid)
    return (lo + hi) / 2


def cover_weights(cells_per_route: dict[str, np.ndarray]) -> dict[str, np.ndarray]:
    """同じマスを複数の路線がカバーするなら、そのマスの人を路線の数で等分する（1 人は 1 本に乗る）。"""
    allc = np.concatenate(list(cells_per_route.values())) if cells_per_route else np.array([], int)
    ids, k = np.unique(allc, return_counts=True)
    cnt = dict(zip(ids.tolist(), k.tolist(), strict=True))
    return {r: np.array([1.0 / cnt[c] for c in cells], float) for r, cells in cells_per_route.items()}


def rider_weight(d_nearest: np.ndarray, d_route_station: np.ndarray, d0: float,
                 detour_m: float = DETOUR_M) -> np.ndarray:
    """マスの人のうち、フィーダーに乗りうる割合: 駅まで歩かない割合（1 − p_walk）。路線の駅がいちばん近い駅より
    detour_m 以上遠ければ 0。"""
    return (1.0 - walk_prob(d_nearest, d0)) * (d_route_station <= d_nearest + detour_m)


def route_potential(pop: np.ndarray, weight: np.ndarray, rider_w: np.ndarray, rate: float,
                    capture: float = FEEDER_CAPTURE) -> float:
    """1 日の乗車（運行時間の外も含む）= Σ pop × w × (1 − p_walk) × u_s × φ。"""
    return float((pop * weight * rider_w).sum() * rate * capture)


def hourly_split(entries: pd.Series, exits: pd.Series, hours=SERVICE_HOURS) -> pd.DataFrame:
    """1 日の入場 + 出場を 1 としたときの、時 h の駅へ向かう（入場）・駅から帰る（出場）割合。index = 時。"""
    tot = float(entries.sum() + exits.sum())
    h = list(hours)
    if tot <= 0:
        return pd.DataFrame({"to_station": 0.0, "from_station": 0.0}, index=h)
    return pd.DataFrame({"to_station": entries.reindex(h, fill_value=0.0).to_numpy() / tot,
                         "from_station": exits.reindex(h, fill_value=0.0).to_numpy() / tot}, index=h)


def band_loads(potential: float, split: pd.DataFrame, bands: pd.DataFrame,
               capacity: float = BUS_CAPACITY) -> pd.DataFrame:
    """時間帯ごとの、片方向の 1 時間の乗車（多い方の向き、時間帯でいちばん多い時）と、1 便の乗客・定員に対する割合。
    bands: band, start_h, end_h, headway_min。"""
    rows = []
    for b in bands.itertuples():
        x = split.loc[(split.index >= b.start_h) & (split.index < b.end_h)]
        peak_dir = float(x.max(axis=1).max()) * potential if len(x) else 0.0
        per_bus = peak_dir * b.headway_min / 60.0
        rows.append({"band": b.band, "dir_riders_per_hour": peak_dir, "load_per_departure": per_bus,
                     "load_factor": per_bus / capacity})
    return pd.DataFrame(rows)


def efficiency_flag(load_factors: pd.Series, headways: pd.Series, max_headway: float = F.MAX_HEADWAY,
                    low: float = LOW_LOAD, high: float = HIGH_LOAD) -> str:
    """路線の本数が乗客に見合うか。
    too_low:  どこかの時間帯で 1 便の乗客が定員を超える
    too_high: いちばん混む時間帯でも定員の low 未満で、運行間隔を 30 分（F.MAX_HEADWAY）の上限まで延ばす余地がある
    floor:    いちばん混む時間帯でも low 未満だが、どの時間帯も最低限（30 分間隔）近くしか走っていない
    ok:       それ以外"""
    if (load_factors > high).any():
        return "too_low"
    if load_factors.max() < low:
        return "floor" if (headways >= max_headway - 2.0).all() else "too_high"
    return "ok"


def demand_shares(station_of_cell: np.ndarray, pop: np.ndarray, near_feeder: np.ndarray, unserved: np.ndarray,
                  rider_w: np.ndarray, stations: list) -> pd.DataFrame:
    """駅ごとの、圏域（その駅がいちばん近く 3.5 km 以内）の需要のうち、フィーダーのバス停から 400 m 以内に住む人の分。
    住民 1 人あたりの利用 u_s は駅の中で一定なので、需要の割合 = 人口の割合。
      share_near_feeder:         フィーダーのバス停から 400 m 以内
      share_near_feeder_new:     そのうち、今は既存のバス停から 400 m 以内に無い人
      share_near_feeder_no_walk: そのうち、駅まで歩かない人の分（1 − p_walk で重み）"""
    rows = []
    for s in stations:
        m = station_of_cell == s
        p = float(pop[m].sum())
        nf = m & near_feeder
        rows.append({"stop_id": s, "catchment_pop": p,
                     "pop_near_feeder": float(pop[nf].sum()), "pop_near_feeder_new": float(pop[nf & unserved].sum()),
                     "pop_near_feeder_no_walk": float((pop * rider_w)[nf].sum()),
                     "pop_no_walk": float((pop * rider_w)[m].sum())})
    x = pd.DataFrame(rows)
    den = x.catchment_pop.where(x.catchment_pop > 0)
    return x.assign(share_near_feeder=(x.pop_near_feeder / den).fillna(0.0),
                    share_near_feeder_new=(x.pop_near_feeder_new / den).fillna(0.0),
                    share_near_feeder_no_walk=(x.pop_near_feeder_no_walk / den).fillna(0.0))


def weighted_share(df: pd.DataFrame, col: str, weight: str = "home_demand") -> float:
    """駅の家の側の需要で重みをつけた割合（= 届く需要の合計 / 需要の合計）。"""
    w = df[weight].to_numpy(float)
    return float((df[col].to_numpy(float) * w).sum() / w.sum()) if w.sum() > 0 else 0.0


# ---------- データ ----------

def station_hourly(stop_ids: list[int]) -> tuple[pd.DataFrame, pd.DataFrame]:
    """駅 × 時の平日の入場・出場（tsh.metro_estimate と同じ集計）。data/processed_v2/p4/ridership にとっておく。"""
    path = CACHE / "station_hourly.parquet"
    if not path.exists():
        path = MAXCOV / "station_hourly.parquet"
    if path.exists():
        x = pd.read_parquet(path)
    else:
        from . import metro as M
        from . import metro_estimate as E
        ff, _, _ = E.load_inputs(M.load_gtfs())
        allid = sorted(ff.stop_id.unique().tolist())
        ent, ext = E.weekday_margins(ff, allid)
        x = pd.concat([ent.stack().rename("entry"), ext.stack().rename("exit")], axis=1)
        x.index.names = ["hour", "stop_id"]
        x = x.reset_index()
        MAXCOV.mkdir(parents=True, exist_ok=True)
        x.to_parquet(path, index=False)
    ent = x.pivot(index="hour", columns="stop_id", values="entry").reindex(columns=stop_ids, fill_value=0.0)
    ext = x.pivot(index="hour", columns="stop_id", values="exit").reindex(columns=stop_ids, fill_value=0.0)
    return ent, ext


def load_routes() -> pd.DataFrame:
    fc = json.loads((RESULTS / "feeder_routes.geojson").read_text(encoding="utf-8"))
    return pd.DataFrame([f["properties"] for f in fc["features"]])


def _bus_km(routes: pd.DataFrame) -> tuple[pd.Series, pd.Series]:
    """路線ごとの 1 日の走行 km = 駅を出る便の数 × 1 周の km（往復は片道の 2 倍、循環は 1 周）と、便の数。"""
    dep = pd.read_csv(RESULTS / "feeder_departures.csv").groupby("route").size()
    cyc = routes.set_index("route").apply(lambda r: r.length_km * (1 if r.kind == "loop" else 2), axis=1)
    return (dep.reindex(cyc.index).fillna(0) * cyc).rename("bus_km_per_day"), dep.rename("departures")


def _bands() -> pd.DataFrame:
    tt = pd.read_csv(RESULTS / "feeder_timetable.csv")
    hrs = tt.band.str.extract(r"(\d+)-(\d+)$").astype(int)
    return tt.assign(start_h=hrs[0], end_h=hrs[1])


def load_base() -> dict:
    """路線によらない部分: 駅・人口、マスごとのいちばん近い駅、駅の u_s、歩く割合の d0（計画の中からも呼ぶ）。"""
    from . import p4_data as DATA
    st = pd.read_parquet(STATION_TABLE)
    pop = pd.read_parquet(POP)
    sxy = DATA.to_utm(st.stop_lon, st.stop_lat)
    pxy = np.c_[pop.x.to_numpy(), pop.y.to_numpy()]
    d_near, i_near = cKDTree(sxy).query(pxy, k=1)
    w = pop["pop"].to_numpy()
    in_catch = d_near <= CATCHMENT_M
    station_of_cell = np.where(in_catch, st.stop_id.to_numpy()[i_near], -1)
    vor = pd.Series(np.bincount(i_near, weights=w * in_catch, minlength=len(st)), index=st.stop_id.to_numpy())
    delhi = st.in_delhi.to_numpy()[i_near] & in_catch
    d0 = calibrate_walk(d_near[delhi], w[delhi])
    return {"st": st, "pop": pop, "sxy": sxy, "d_near": d_near, "w": w, "ptree": cKDTree(pxy),
            "station_of_cell": station_of_cell, "u": station_rates(st.set_index("stop_id").demand, vor),
            "d0": d0, "unserved": ~pop.served.to_numpy()}


def cells_of_stops(base: dict, stops_utm: dict[str, np.ndarray], walk_m: float = WALK_M) -> dict[str, np.ndarray]:
    """路線ごとの、バス停から walk_m 以内のマスの番号。stops_utm: 路線 → バス停の UTM 座標。"""
    cells = {}
    for name, xy in stops_utm.items():
        hit = base["ptree"].query_ball_point(np.asarray(xy, float), r=walk_m)
        cells[name] = np.array(sorted({c for ix in hit for c in ix}), int)
    return cells


def load_inputs() -> dict:
    """駅・人口・路線と、マスごとのいちばん近い駅、駅の u_s、歩く割合の d0、路線ごとのマス（results/p4 の計画）。"""
    from . import p4_data as DATA
    base = load_base()
    routes = load_routes()
    stops = {r.route: DATA.to_utm(np.array(r.stops)[:, 0], np.array(r.stops)[:, 1]) for r in routes.itertuples()}
    return base | {"routes": routes, "cells": cells_of_stops(base, stops)}


def _potential(ctx: dict, cells: np.ndarray, wt: np.ndarray, sx: np.ndarray, rate: float,
               capture: float) -> tuple[float, np.ndarray]:
    pop = ctx["pop"]
    d_rs = np.hypot(pop.x.to_numpy()[cells] - sx[0], pop.y.to_numpy()[cells] - sx[1])
    rw = rider_weight(ctx["d_near"][cells], d_rs, ctx["d0"])
    return route_potential(ctx["w"][cells], wt, rw, rate, capture), rw


def _route_row(r, ctx: dict, wt: np.ndarray, cells: np.ndarray, capture: float, extra: dict) -> tuple[dict, list]:
    st, w = ctx["st"], ctx["w"]
    s = extra["sid"][r.station]
    sx = ctx["sxy"][int(np.flatnonzero(st.stop_id.to_numpy() == s)[0])]
    pot, rw = _potential(ctx, cells, wt, sx, float(ctx["u"][s]), capture)
    # 上限の目安: 既存のバス停から 400 m 以内の人も、駅へはフィーダーを使うとしたら
    pot_all, _ = _potential(ctx, ctx["cells"][r.route], extra["wt_all"][r.route], sx, float(ctx["u"][s]), capture)
    ent, ext = extra["ent"][s], extra["ext"][s]
    split = hourly_split(ent, ext)
    daily = pot * float(split.to_numpy().sum())
    catch_all = float(w[ctx["ptree"].query_ball_point(sx, r=CATCHMENT_M)].sum())
    alpha = ALPHA_PLAN * float((ent + ext).reindex(list(SERVICE_HOURS)).sum()) * r.new_people / catch_all
    bt = extra["bands"][extra["bands"].route == r.route]
    bl = band_loads(pot, split, bt)
    hw = bt.set_index("band").headway_min
    pk = bl.loc[bl.dir_riders_per_hour.idxmax()]
    floor_buses = int(np.ceil(float(bt.cycle_min.max()) / F.MAX_HEADWAY))
    bus_km = float(extra["bus_km"][r.route])
    row = {
        "route": r.route, "station": r.station, "kind": r.kind, "length_km": r.length_km,
        "new_people": r.new_people, "new_people_split": round(float((w[cells] * wt).sum())),
        "new_people_not_walking_to_metro": round(float((w[cells] * wt * rw).sum())),
        "station_home_uses_per_resident": round(float(ctx["u"][s]), 4),
        "daily_riders": round(daily),
        "daily_riders_if_served_people_also_ride": round(pot_all * float(split.to_numpy().sum())),
        "peak_hour_riders_one_way": round(float(pk.dir_riders_per_hour)),
        "peak_band": pk.band, "buses_peak": r.buses_peak, "buses_for_30min_all_day": floor_buses,
        "riders_per_bus": round(daily / max(r.buses_peak, 1), 1),
        "departures_per_day": int(extra["deps"].get(r.route, 0)), "bus_km_per_day": round(bus_km, 1),
        "riders_per_bus_km": round(daily / max(bus_km, 1e-9), 3),
        "peak_load_per_departure": round(float(bl.load_per_departure.max()), 1),
        "peak_load_factor": round(float(bl.load_factor.max()), 3),
        "min_headway_min": float(hw.min()), "max_headway_min": float(hw.max()),
        "efficiency": efficiency_flag(bl.load_factor, hw.reindex(bl.band)),
        "alpha15_daily_demand": round(alpha),
    }
    return row, [{"route": r.route} | x for x in bl.round(3).to_dict("records")]


def estimate(ctx: dict, capture: float = FEEDER_CAPTURE) -> tuple[pd.DataFrame, pd.DataFrame]:
    """路線ごとの利用者（route_riders）と、時間帯ごとの 1 便の乗客（band_loads）。"""
    st = ctx["st"]
    sid = dict(zip(st[st.in_delhi].stop_name, st[st.in_delhi].stop_id, strict=True))
    unserved = ctx["unserved"]
    new_cells = {r: c[unserved[c]] for r, c in ctx["cells"].items()}
    wt = cover_weights(new_cells)
    ent, ext = station_hourly(list(sid.values()))
    bus_km, deps = _bus_km(ctx["routes"])
    extra = {"wt_all": cover_weights(ctx["cells"]), "sid": sid, "ent": ent, "ext": ext, "bands": _bands(),
             "bus_km": bus_km, "deps": deps}
    rows, loads = [], []
    for r in ctx["routes"].itertuples():
        row, ld = _route_row(r, ctx, wt[r.route], new_cells[r.route], capture, extra)
        rows.append(row)
        loads += ld
    out = pd.DataFrame(rows).sort_values("daily_riders", ascending=False).reset_index(drop=True)
    return out, pd.DataFrame(loads)


def station_demand(ctx: dict, routes: pd.DataFrame) -> pd.DataFrame:
    """候補の駅（デリー市内・需要 MIN_DEMAND 以上）ごとの、駅の需要のうちフィーダーのバス停から 400 m 以内の割合。"""
    st = ctx["st"]
    cand = st[st.in_delhi & (st.demand >= MIN_DEMAND)]
    near = np.zeros(len(ctx["w"]), bool)
    for c in ctx["cells"].values():
        near[c] = True
    rw = 1.0 - walk_prob(ctx["d_near"], ctx["d0"])
    x = demand_shares(ctx["station_of_cell"], ctx["w"], near, ctx["unserved"], rw, cand.stop_id.tolist())
    x = cand[["stop_id", "stop_name", "demand"]].merge(x, on="stop_id")
    x["home_demand"] = ctx["u"].reindex(x.stop_id).to_numpy() * x.catchment_pop
    x["has_feeder"] = x.stop_name.isin(set(routes.station))
    cols = ["catchment_pop", "pop_near_feeder", "pop_near_feeder_new", "pop_near_feeder_no_walk", "pop_no_walk",
            "home_demand"]
    x[cols] = x[cols].round()
    return x.round(4).sort_values("share_near_feeder", ascending=False).reset_index(drop=True)


def _demand_summary(sd: pd.DataFrame) -> dict:
    def block(x: pd.DataFrame) -> dict:
        return {"stations": int(len(x)), "weekday_entries_exits": round(float(x.demand.sum())),
                "home_end_demand": round(float(x.home_demand.sum())),
                "share_near_feeder_%": round(weighted_share(x, "share_near_feeder") * 100, 2),
                "share_near_feeder_new_%": round(weighted_share(x, "share_near_feeder_new") * 100, 2),
                "share_near_feeder_no_walk_%": round(weighted_share(x, "share_near_feeder_no_walk") * 100, 2)}
    return {"definition": "home-end demand of a station = HOME_SHARE x min(D_s/P_s, cap) x residents of its "
                          "catchment (nearest station, within 3.5 km); share = part of it living within 400 m of "
                          "any feeder stop; 'new' = of whom no existing bus stop within 400 m; 'no_walk' = weighted "
                          "by 1 - p_walk(distance to nearest station)",
            "stations_with_feeder": block(sd[sd.has_feeder]), "all_candidate_stations": block(sd)}


def summarize(df: pd.DataFrame, low: pd.DataFrame, high: pd.DataFrame, ctx: dict, sd: pd.DataFrame) -> dict:
    tot = float(df.daily_riders.sum())
    q = df.daily_riders.quantile([0.1, 0.25, 0.5, 0.75, 0.9]).round().astype(int)
    excess = df[df.efficiency == "too_high"]
    return {
        "routes": int(len(df)), "stations": int(df.station.nunique()),
        "daily_riders": round(tot), "daily_riders_range": [round(float(low.daily_riders.sum())),
                                                           round(float(high.daily_riders.sum()))],
        "daily_riders_if_served_people_also_ride": round(float(df.daily_riders_if_served_people_also_ride.sum())),
        "peak_hour_riders_one_way": round(float(df.peak_hour_riders_one_way.sum())),
        "riders_per_bus": round(tot / df.buses_peak.sum(), 1),
        "riders_per_bus_km": round(tot / df.bus_km_per_day.sum(), 3),
        "bus_km_per_day": round(float(df.bus_km_per_day.sum())),
        "newly_served_people": round(float(df.new_people.sum())),
        "newly_served_not_walking_to_metro": round(float(df.new_people_not_walking_to_metro.sum())),
        "riders_per_newly_served_person": round(tot / df.new_people.sum(), 4),
        "route_daily_riders_quantiles": {f"p{int(k * 100)}": int(v) for k, v in q.items()},
        "routes_under_50_riders": int((df.daily_riders < 50).sum()),
        "top_10_routes_share_%": round(float(df.daily_riders.head(10).sum()) / tot * 100, 1),
        "max_peak_load_factor": float(df.peak_load_factor.max()),
        "efficiency_counts": df.efficiency.value_counts().to_dict(),
        "buses_above_30min_floor_on_too_high_routes": int((excess.buses_peak - excess.buses_for_30min_all_day).sum()),
        "routes_flagged": df[df.efficiency.isin(["too_high", "too_low"])][
            ["route", "efficiency", "daily_riders", "peak_load_factor", "min_headway_min", "buses_peak",
             "buses_for_30min_all_day"]].to_dict("records"),
        "alpha15_daily_demand": round(float(df.alpha15_daily_demand.sum())),
        "ratio_to_alpha15": round(tot / float(df.alpha15_daily_demand.sum()), 3),
        "rank_correlation_with_alpha15": round(float(df.daily_riders.corr(df.alpha15_daily_demand,
                                                                          method="spearman")), 3),
        "station_demand_share": _demand_summary(sd),
        "calibrated": {"walk_zero_m": round(ctx["d0"]),
                       "city_entries_exits_per_resident": round(float(
                           ctx["st"].demand.sum() / ctx["w"][ctx["station_of_cell"] >= 0].sum()), 4)},
        "assumptions": {"home_share": HOME_SHARE, "rate_cap_x_city_mean": RATE_CAP,
                        "feeder_capture": round(FEEDER_CAPTURE, 3), "feeder_capture_range": list(CAPTURE_RANGE),
                        "walk_share_to_metro": WALK_SHARE, "bus_share_to_metro": BUS_ACCESS_SHARE,
                        "walk_all_m": WALK_ALL_M, "detour_m": DETOUR_M, "catchment_m": CATCHMENT_M,
                        "walk_to_stop_m": WALK_M, "bus_capacity": BUS_CAPACITY, "low_load": LOW_LOAD,
                        "high_load": HIGH_LOAD, "service_hours": [SERVICE_HOURS.start, SERVICE_HOURS.stop]},
    }


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    ctx = load_inputs()
    df, loads = estimate(ctx)
    low, _ = estimate(ctx, CAPTURE_RANGE[0])
    high, _ = estimate(ctx, CAPTURE_RANGE[1])
    sd = station_demand(ctx, ctx["routes"])
    OUT.mkdir(parents=True, exist_ok=True)
    df.to_csv(OUT / "route_riders.csv", index=False)
    loads.to_csv(OUT / "route_band_loads.csv", index=False)
    sd.to_csv(OUT / "station_demand_share.csv", index=False)
    s = summarize(df, low, high, ctx, sd)
    (OUT / "ridership_summary.json").write_text(json.dumps(s, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps({k: v for k, v in s.items() if k != "routes_flagged"}, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
