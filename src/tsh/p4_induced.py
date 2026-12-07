"""問題4: フィーダーで「増える」地下鉄の利用（induced demand）と、台数の使い方の見せ方
（python -m tsh.p4_induced [--ridership] で results/p4/induced に書き出し、文書の数字も書きかえる
（tsh.p4_induced_docs）。報告だけで、路線や台数は変えない）。

tsh.p4_ridership は「今地下鉄に乗っている人」のうちフィーダーに乗りかえる人だけを数える控えめな下限。
ここでは、フィーダーで駅に行きやすくなった人が新しく地下鉄に乗る分を足す。

  1. 距離による減衰（distance-decay）を我々のデータで推定する。
     駅 s の住民 1 人あたりの利用 u_s = D_s / P_s（tsh.p4_ridership と同じ、市の平均の 3 倍で頭打ち）を、
     圏域の住民の駅までの距離の分布で説明する:
        u_s = a × exp(κ × CBD_s) × Σ_b P_sb g(d_b) / P_s,   g(d) = exp(−d / λ)
     P_sb = 駅 s がいちばん近い人のうち、距離帯 b（250 m 刻み、3.5 km まで）に住む人。CBD_s = ラジーヴ・チョウクから
     の距離（都心の駅は住む人以外の利用が多いので、その分を κ で吸収する）。log をとって人口で重みをつけた最小二乗、
     λ は格子で探す。λ の幅は駅を選び直すブートストラップの 10・50・90 パーセンタイル。
  2. フィーダーでの駅までの「一般化した時間」（乗車中の時間の何分ぶんか）:
        T = w_walk × 歩き（バス停まで）+ w_wait × 運行間隔 / 2 + w_ivt × 乗車 + 乗車の抵抗 B
     これを歩く時間の重みで割り戻して「実質的な駅までの距離」d_eff = T × 歩く速さ / (w_walk × 遠回り) にする。
  3. マス c（新しくカバーされた人。tsh.p4_ridership と同じマス・同じ等分の重み w_rc）の増える利用:
        ΔR_c = pop_c × w_rc × u_s / ḡ_s × max(g(d_eff) − g(d_c), 0) × S_s
     ḡ_s = 駅 s の圏域の人口で平均した g（駅全体の利用 u_s は変えずに、距離による差だけを当てはめる）、
     d_c = いちばん近い駅までの直線距離、S_s = 運行時間（6〜22 時）の割合。増えた利用はフィーダーで駅に来る
     （そのための d_eff なので）。
  重み w_walk, w_wait, w_ivt, B は英国運輸省 TAG M3.2 表 1 の幅（下の SCENARIOS）。
"""
from __future__ import annotations

import json
import sys
from dataclasses import dataclass

import numpy as np
import pandas as pd
from scipy.spatial import cKDTree

from . import common as C
from . import p4_fleet as F
from . import p4_ridership as RD

RESULTS = C.RESULTS / "p4"
OUT = RESULTS / "induced"
BAND_M = 250                # 距離帯の幅
CBD_STATION = "Rajiv Chowk"
LAMBDAS = np.geomspace(200, 20_000, 49)    # λ の候補（m）
N_BOOT = 500
WALK_M_PER_MIN = 75.0       # 歩く速さ 4.5 km/h（仮定）
WALK_DETOUR = 1.3           # 直線距離に対する道のりの比（tsh.p4_plan.DEPOT_DETOUR と同じ）
LAYOVER_MIN = 5.0           # 折り返しの待ち（tsh.p4_plan.LAYOVER_MIN と同じ）
FLEET = 500
LOW_RIDERS = 50             # 「乗客の少ない路線」: 既存 + 増える分（中央）が 1 日 50 人未満


@dataclass(frozen=True)
class Scenario:
    """一般化した時間の重み（乗車中の時間 = 1 ではなく、バスの乗車も w_ivt で重みをつける）。
    出典: 英国運輸省 TAG unit M3.2（2024 年 5 月）表 1 の推奨幅 — 歩き（アクセス）1.5〜2.0、待ち 1.5〜2.5、
    バスの乗車 1〜1.4、乗車の抵抗 2〜10 分。Wardman (2004) は歩き・待ちを乗車中の 2 倍とする慣行を検証している。
    歩きの重みを上げると、待ち・乗車が相対的に軽くなって d_eff が縮む（増える利用が多くなる）ので、
    low は歩き 1.5・待ち 2.5、high は歩き 2.0・待ち 1.5。"""
    name: str
    w_walk: float
    w_wait: float
    w_ivt: float
    boarding_min: float
    lam_q: int              # λ のブートストラップのパーセンタイル（λ が大きい = 減衰がゆるい = 増える分が少ない）


SCENARIOS = (Scenario("low", 1.5, 2.5, 1.4, 10.0, 90),
             Scenario("mid", 1.75, 2.0, 1.2, 5.0, 50),
             Scenario("high", 2.0, 1.5, 1.0, 2.0, 10))


# ---------- 計算（データを読まない部分。テストする）----------

def decay(d: np.ndarray, lam: float) -> np.ndarray:
    """駅からの距離 d の住民 1 人あたりの利用の相対値 g(d) = exp(−d / λ)。"""
    return np.exp(-np.asarray(d, float) / lam)


def band_population(station_idx: np.ndarray, d: np.ndarray, pop: np.ndarray, n_stations: int,
                    band_m: float = BAND_M, max_m: float = RD.CATCHMENT_M) -> tuple[np.ndarray, np.ndarray]:
    """駅 × 距離帯の住民（駅 = いちばん近い駅、max_m より遠い人は数えない）と、距離帯の中央の距離。"""
    edges = np.arange(0.0, max_m + band_m, band_m)
    m = (d <= max_m) & (station_idx >= 0)
    b = np.minimum(np.digitize(d[m], edges) - 1, len(edges) - 2)
    P = np.zeros((n_stations, len(edges) - 1))
    np.add.at(P, (station_idx[m], b), pop[m])
    return P, (edges[:-1] + edges[1:]) / 2


def fit_decay(P: np.ndarray, D: np.ndarray, mid: np.ndarray, cov: np.ndarray | None = None,
              lams: np.ndarray = LAMBDAS, cap: float = RD.RATE_CAP) -> dict:
    """log u_s = log a + log(Σ_b P_sb g_b / P_s) + κ cov_s を人口で重みをつけて最小二乗。λ は格子で最もよいもの。
    u_s = D_s / P_s は市の平均の cap 倍で頭打ち。利用 0・住民 0 の駅は除く。"""
    ps = P.sum(1)
    ok = (ps > 0) & (D > 0)
    u = D[ok] / ps[ok]
    u = np.minimum(u, cap * D[ok].sum() / ps[ok].sum())
    X0 = np.ones((ok.sum(), 1)) if cov is None else np.c_[np.ones(ok.sum()), np.asarray(cov)[ok]]
    sw = np.sqrt(ps[ok])
    best = None
    for lam in lams:
        x = (P[ok] @ decay(mid, lam)) / ps[ok]
        y = np.log(u) - np.log(x)
        beta, *_ = np.linalg.lstsq(X0 * sw[:, None], y * sw, rcond=None)
        sse = float((ps[ok] * (y - X0 @ beta) ** 2).sum())
        if best is None or sse < best["sse"]:
            best = {"lam": float(lam), "beta": beta.tolist(), "sse": sse, "n": int(ok.sum())}
    return best


def bootstrap_lambda(P: np.ndarray, D: np.ndarray, mid: np.ndarray, cov: np.ndarray | None = None,
                     n: int = N_BOOT, seed: int = 0, lams: np.ndarray = LAMBDAS) -> np.ndarray:
    """駅を選び直して fit_decay を n 回。λ の配列。"""
    rng = np.random.default_rng(seed)
    out = np.empty(n)
    for i in range(n):
        s = rng.integers(0, len(D), len(D))
        out[i] = fit_decay(P[s], D[s], mid, None if cov is None else np.asarray(cov)[s], lams)["lam"]
    return out


def access_time(walk_m: np.ndarray, headway_min: float, ivt_min: np.ndarray, sc: Scenario,
                walk_speed: float = WALK_M_PER_MIN, detour: float = WALK_DETOUR) -> np.ndarray:
    """フィーダーでの駅までの一般化した時間（乗車中の分ぶん）。walk_m はバス停までの直線距離。"""
    walk = np.asarray(walk_m, float) * detour / walk_speed
    return sc.w_walk * walk + sc.w_wait * headway_min / 2 + sc.w_ivt * np.asarray(ivt_min, float) + sc.boarding_min


def effective_distance(t_gen: np.ndarray, sc: Scenario, walk_speed: float = WALK_M_PER_MIN,
                       detour: float = WALK_DETOUR) -> np.ndarray:
    """一般化した時間 t_gen を、歩いて同じ重さになる駅までの直線距離に直す。"""
    return np.asarray(t_gen, float) * walk_speed / (sc.w_walk * detour)


def induced_uses(pop: np.ndarray, weight: np.ndarray, d_now: np.ndarray, d_eff: np.ndarray, ok: np.ndarray,
                 u: float, gbar: float, lam: float) -> np.ndarray:
    """マスごとの増える 1 日の利用（入場 + 出場、運行時間の割合をかける前）。
    = pop × w × u / ḡ × max(g(d_eff) − g(d_now), 0)、ok でないマス（遠回りすぎる）は 0。"""
    if gbar <= 0:
        return np.zeros(len(pop))
    gain = np.maximum(decay(d_eff, lam) - decay(d_now, lam), 0.0)
    return np.asarray(pop, float) * weight * (u / gbar) * gain * np.asarray(ok, float)


def along_route_km(stops_xy: np.ndarray, station_xy: np.ndarray) -> np.ndarray:
    """バス停ごとの、駅の端のバス停からの道のり（バス停をつないだ直線の和、km）。駅に近い端から数える。"""
    xy = np.asarray(stops_xy, float)
    if np.hypot(*(xy[-1] - station_xy)) < np.hypot(*(xy[0] - station_xy)):
        xy = xy[::-1]
        rev = True
    else:
        rev = False
    seg = np.r_[0.0, np.hypot(*np.diff(xy, axis=0).T)]
    cum = np.cumsum(seg) / 1000
    return cum[::-1] if rev else cum


def floor_split(buses: pd.Series, floor: pd.Series) -> pd.DataFrame:
    """台数を「終日 30 分（F.MAX_HEADWAY）間隔に要る最低限」と「需要に合わせて足した分」に分ける。"""
    f = np.minimum(floor, buses)
    return pd.DataFrame({"buses": buses, "floor_buses": f, "demand_buses": buses - f})


def wait_and_load(riders: pd.Series, peak_one_way: pd.Series, cycle_min: pd.Series, buses: pd.Series,
                  capacity: float = RD.BUS_CAPACITY) -> dict:
    """利用者で重みをつけた平均の待ち（運行間隔の半分）と、混む時間の 1 便の乗客・定員に対する割合。
    運行間隔 = 1 周 / 台数（終日同じ台数とした近似）。"""
    hw = cycle_min / buses.clip(lower=1)
    load = peak_one_way * hw / 60
    rpb = riders / buses.clip(lower=1)
    return {"mean_wait_min": round(float((riders * hw / 2).sum() / riders.sum()), 2),
            "max_peak_load_factor": round(float((load / capacity).max()), 3),
            "routes_over_capacity": int((load > capacity).sum()),
            "riders_per_bus_p10_p50_p90": [round(float(x), 1) for x in rpb.quantile([0.1, 0.5, 0.9])],
            "max_headway_min": round(float(hw.max()), 1)}


# ---------- データ ----------

def decay_inputs(ctx: dict) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """デリー市内の駅の、距離帯ごとの住民 P、利用 D、距離帯の中央、ラジーヴ・チョウクからの距離（km）。"""
    st = ctx["st"]
    sids = st.stop_id.to_numpy()
    pos = {s: i for i, s in enumerate(sids)}
    soc = ctx["station_of_cell"]
    idx = np.array([pos.get(s, -1) for s in soc])
    P, mid = band_population(idx, ctx["d_near"], ctx["w"], len(sids))
    cbd = ctx["sxy"][int(np.flatnonzero(st.stop_name.to_numpy() == CBD_STATION)[0])]
    dcbd = np.hypot(*(ctx["sxy"] - cbd).T) / 1000
    keep = st.in_delhi.to_numpy()
    return P[keep], st.demand.to_numpy(float)[keep], mid, dcbd[keep]


def station_gbar(ctx: dict, lam: float) -> pd.Series:
    """駅の圏域の人口で平均した g(d)。"""
    soc, w = ctx["station_of_cell"], ctx["w"]
    m = soc >= 0
    g = decay(ctx["d_near"][m], lam)
    x = pd.DataFrame({"s": soc[m], "wg": w[m] * g, "w": w[m]}).groupby("s").sum()
    return x.wg / x.w


def route_service(routes: pd.DataFrame) -> pd.DataFrame:
    """路線ごとの、時間で重みをつけた平均の運行間隔、1 周の最大（分）、平均の速さ（km/分、折り返しを除く）。"""
    tt = RD._bands()
    tt["hours"] = tt.end_h - tt.start_h
    r = routes.set_index("route")
    lay = np.where(r.kind.reindex(tt.route).to_numpy() == "loop", 1, 2) * LAYOVER_MIN
    if "recovery_min" in tt:   # 遅い日への余裕は走る時間に入れない（ふつうの日は折り返しで待つ）
        lay = lay + tt.recovery_min.to_numpy()
    tt["speed"] = r.cycle_km.reindex(tt.route).to_numpy() / (tt.cycle_min - lay).clip(lower=1)
    g = tt.groupby("route")
    return pd.DataFrame({"headway_mean": g.apply(lambda x: (x.headway_min * x.hours).sum() / x.hours.sum()),
                         "cycle_max": g.cycle_min.max(),
                         "speed_km_min": g.apply(lambda x: (x.speed * x.hours).sum() / x.hours.sum())})


def station_xy(ctx: dict, stop_id) -> np.ndarray:
    return ctx["sxy"][int(np.flatnonzero(ctx["st"].stop_id.to_numpy() == stop_id)[0])]


def route_cells(ctx: dict, stops_utm: np.ndarray, kind: str, length_km: float, station: np.ndarray,
                cells: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """マスごとの、路線のいちばん近いバス停までの直線距離（m）と、そこから駅までの道のり（km）。"""
    sxy = np.asarray(stops_utm, float)
    along = along_route_km(sxy, station)
    if kind == "loop":            # 循環は一方向なので、行き・帰りを平均すると 1 周の半分
        along = np.full(len(along), length_km / 2)
    pxy = np.c_[ctx["pop"].x.to_numpy()[cells], ctx["pop"].y.to_numpy()[cells]]
    dist, j = cKDTree(sxy).query(pxy, k=1)
    return dist, along[j]


def induced_cells(ctx: dict, s, cells: np.ndarray, wt: np.ndarray, geo: tuple, headway: float, speed: float,
                  sc: Scenario, lam: float, gbar: float) -> tuple[np.ndarray, np.ndarray]:
    """路線のマスごとの増える利用（運行時間の割合をかける前）と d_eff。geo = route_cells の返り値。"""
    sxy = station_xy(ctx, s)
    walk, along = geo
    t = access_time(walk, headway, along / max(speed, 1e-9), sc)
    d_eff = effective_distance(t, sc)
    d_now = ctx["d_near"][cells]
    d_rs = np.hypot(ctx["pop"].x.to_numpy()[cells] - sxy[0], ctx["pop"].y.to_numpy()[cells] - sxy[1])
    ok = d_rs <= d_now + RD.DETOUR_M
    return induced_uses(ctx["w"][cells], wt, d_now, d_eff, ok, float(ctx["u"][s]), gbar, lam), d_eff


def induced_by_route(ctx: dict, sc: Scenario, lam: float, prep: dict) -> pd.DataFrame:
    gbar = station_gbar(ctx, lam)
    rows = []
    for r in ctx["routes"].itertuples():
        s = prep["sid"][r.station]
        cells = prep["new_cells"][r.route]
        sv = prep["svc"].loc[r.route]
        x, d_eff = induced_cells(ctx, s, cells, prep["wt"][r.route], prep["geo"][r.route], float(sv.headway_mean),
                                 float(sv.speed_km_min), sc, lam, float(gbar.get(s, 0.0)))
        gain = x > 0
        rows.append({"route": r.route, f"induced_{sc.name}": float(x.sum()) * prep["svc_share"][s],
                     f"people_gaining_{sc.name}": float((ctx["w"][cells] * prep["wt"][r.route])[gain].sum()),
                     f"median_eff_dist_m_{sc.name}": float(np.median(d_eff)) if len(d_eff) else np.nan})
    return pd.DataFrame(rows).set_index("route")


def station_ids(ctx: dict) -> dict:
    st = ctx["st"]
    return dict(zip(st[st.in_delhi].stop_name, st[st.in_delhi].stop_id, strict=True))


def service_shares(sid: dict) -> dict:
    """駅ごとの、運行時間（6〜22 時）の入場 + 出場の割合。"""
    ent, ext = RD.station_hourly(list(sid.values()))
    return {s: float(RD.hourly_split(ent[s], ext[s]).to_numpy().sum()) for s in sid.values()}


def prepare(ctx: dict) -> dict:
    from . import p4_data as DATA
    sid = station_ids(ctx)
    new_cells = {r: c[ctx["unserved"][c]] for r, c in ctx["cells"].items()}
    geo = {}
    for r in ctx["routes"].itertuples():
        stops = np.array(r.stops)
        geo[r.route] = route_cells(ctx, DATA.to_utm(stops[:, 0], stops[:, 1]), r.kind, r.length_km,
                                   station_xy(ctx, sid[r.station]), new_cells[r.route])
    return {"sid": sid, "new_cells": new_cells, "wt": RD.cover_weights(new_cells), "svc_share": service_shares(sid),
            "svc": route_service(ctx["routes"]), "geo": geo}


def compare_allocation(df: pd.DataFrame, svc: pd.DataFrame) -> dict:
    """台数の配分の需要を、人口ベース（α = 15%）と推定利用者（既存 + 増える分の中央）にした場合の比較。
    どちらも 1 日の需要・終日の最大の 1 周で allocate_buses を解く近似（計画は時間帯ごとに解いている）。"""
    x = df.set_index("route")
    base = pd.DataFrame({"cycle_min": svc.cycle_max.reindex(x.index)})
    riders = x.total_mid
    peak = x.peak_hour_riders_one_way * x.total_mid / x.daily_riders.clip(lower=1)
    out = {}
    low = riders < LOW_RIDERS
    top = riders.sort_values(ascending=False).index[:20]
    for name, dem in [("population_alpha15", x.alpha15_daily_demand), ("estimated_riders", riders)]:
        n = F.allocate_buses(base.assign(demand=dem.clip(lower=1e-6)), fleet=FLEET)
        fs = floor_split(n, np.ceil(base.cycle_min / F.MAX_HEADWAY).astype(int))
        out[name] = {"buses": int(n.sum()), "floor_buses": int(fs.floor_buses.sum()),
                     "demand_buses": int(fs.demand_buses.sum()),
                     **wait_and_load(riders, peak, base.cycle_min, n),
                     f"routes_under_{LOW_RIDERS}_riders": int(low.sum()),
                     "buses_on_those_routes": int(n[low].sum()),
                     "floor_buses_on_those_routes": int(fs.floor_buses[low].sum()),
                     "those_routes_at_floor": int((fs.demand_buses[low] == 0).sum()),
                     "demand_buses_on_top_20_routes": int(fs.demand_buses[top].sum())}
    out["note"] = ("riders (existing + induced, mid) are the weights in both rows; total riders per bus is "
                   "the same (same riders, 500 buses), only the spread across routes changes")
    return out


PLAN_KEYS = ("buses_peak", "mean_wait_min", "mean_wait_riders_min", "mean_wait_newly_served_min",
             "riders_daily_existing", "riders_daily_induced_mid", "riders_daily_total_mid", "riders_per_bus_mid",
             "max_peak_load_factor", "floor_buses", "demand_buses", f"routes_under_{LOW_RIDERS}_riders",
             "buses_on_low_rider_routes", "low_rider_routes_at_floor", "people_newly_served", "all_range_ok",
             "min_km_left_incl_depot", "chargers_total")


def newly_served(df: pd.DataFrame) -> int:
    """路線網で新しくカバーする人（feeder_summary.json。無ければ路線ごとの和）。"""
    path = RESULTS / "feeder_summary.json"
    if path.exists():
        return int(json.loads(path.read_text(encoding="utf-8"))["people_newly_served"])
    return round(float(df.new_people.sum()))


def plan_vs_population() -> dict:
    """計画（台数を推定利用者で配る、tsh.p4_compare の ours）と、前の配り方（人口ベース、fleet_by_population）の
    指標（tsh.p4_plan.metrics）。results/p4/compare.json が無い・古い（指標が無い）ときは空。"""
    path = RESULTS / "compare.json"
    if not path.exists():
        return {}
    rows = {r["strategy"]: r for r in json.loads(path.read_text(encoding="utf-8"))}
    if "fleet_by_population" not in rows or "mean_wait_riders_min" not in rows.get("ours", {}):
        return {}
    out = {k: {key: rows[k].get(key) for key in PLAN_KEYS} for k in ("ours", "fleet_by_population")}
    out["fleet_iterations"] = rows["ours"].get("fleet_iterations", [])
    return out


def summarize(df: pd.DataFrame, fit: dict, boot: np.ndarray, lam: dict, alloc: dict) -> dict:
    bus_km = float(df.bus_km_per_day.sum())
    buses = float(df.buses_peak.sum())
    ex = float(df.daily_riders.sum())
    tot = {s.name: round(float(df[f"induced_{s.name}"].sum())) for s in SCENARIOS}
    low_r = df.total_mid < LOW_RIDERS
    fs = {"floor_buses": int(df.floor_buses.sum()), "demand_buses": int(df.demand_buses.sum())}
    top = df.sort_values("total_mid", ascending=False)
    return {
        "induced_daily_riders": tot,
        "existing_daily_riders": round(ex),
        "total_daily_riders": {k: round(ex + v) for k, v in tot.items()},
        "riders_per_bus": {k: round((ex + v) / buses, 1) for k, v in tot.items()},
        "riders_per_bus_km": {k: round((ex + v) / bus_km, 3) for k, v in tot.items()},
        "existing_riders_per_bus": round(ex / buses, 1),
        "people_gaining_access_mid": round(float(df.people_gaining_mid.sum())),
        "routes_with_no_induced": {s.name: int((df[f"induced_{s.name}"] <= 0).sum()) for s in SCENARIOS},
        "top_10_routes_share_of_induced_mid_%": round(float(df.induced_mid.nlargest(10).sum()
                                                            / max(df.induced_mid.sum(), 1e-9)) * 100, 1),
        "median_effective_distance_m_mid": round(float(df.median_eff_dist_m_mid.median())),
        "newly_served_people": newly_served(df),
        "plan": {"routes": int(len(df)), "stations": int(df.station.nunique()), "bus_km_per_day": round(bus_km)},
        "low_riders_threshold": LOW_RIDERS,
        "decay": {"stations_used": fit["n"], "lambda_m_fit": round(fit["lam"]),
                  "cbd_coef_per_km": round(fit["beta"][1], 4),
                  "lambda_m_bootstrap_p10_p50_p90": [round(float(np.percentile(boot, q))) for q in (10, 50, 90)],
                  "lambda_m_used": {k: round(v) for k, v in lam.items()},
                  "g_ratio_2km_over_500m_mid": round(float(decay(2000, lam["mid"]) / decay(500, lam["mid"])), 3)},
        "fleet_split": {**fs, "buses": int(buses),
                        "routes_at_floor": int((df.demand_buses == 0).sum()),
                        f"routes_under_{LOW_RIDERS}_riders_mid": int(low_r.sum()),
                        "buses_on_those_routes": int(df.buses_peak[low_r].sum()),
                        "floor_buses_on_those_routes": int(df.floor_buses[low_r].sum()),
                        "those_routes_at_floor": int((df.demand_buses[low_r] == 0).sum()),
                        "top_20_routes_by_total_mid": {
                            "share_of_riders_%": round(float(top.total_mid.head(20).sum() / top.total_mid.sum()) * 100,
                                                       1),
                            "share_of_demand_buses_%": round(float(top.demand_buses.head(20).sum())
                                                             / max(fs["demand_buses"], 1) * 100, 1)}},
        "allocation_compare": alloc,
        "plan_vs_population": plan_vs_population(),
        "scenarios": [s.__dict__ for s in SCENARIOS],
        "assumptions": {"walk_m_per_min": WALK_M_PER_MIN, "walk_detour": WALK_DETOUR, "band_m": BAND_M,
                        "cbd_station": CBD_STATION, "n_bootstrap": N_BOOT, "rate_cap_x_city_mean": RD.RATE_CAP},
        "sources": {"weights": "UK DfT TAG unit M3.2 Public Transport Assignment Modelling (May 2024), Table 1",
                    "weights_url": "https://assets.publishing.service.gov.uk/media/664f4a03f34f9b5a56adcd6d/"
                                   "tag-m3-2-public-transport-assignment.pdf",
                    "walk_wait_review": "Wardman, M. (2004) Public transport values of time. Transport Policy 11(4)",
                    "walk_wait_review_url": "https://eprints.whiterose.ac.uk/3393/"},
    }


def main(argv: list[str] | None = None) -> None:
    """python -m tsh.p4_induced [--ridership] [--no-docs]
    --ridership: 先に tsh.p4_ridership を走らせて results/p4/ridership を今の計画で作り直す。
    --no-docs:   文書（docs/p4_induced_demand.md、技術ノート 9.6 節、README の 3 行）を書きかえない。"""
    args = sys.argv[1:] if argv is None else argv
    sys.stdout.reconfigure(encoding="utf-8")
    if "--ridership" in args:
        RD.main()
    ctx = RD.load_inputs()
    P, D, mid, dcbd = decay_inputs(ctx)
    fit = fit_decay(P, D, mid, dcbd)
    boot = bootstrap_lambda(P, D, mid, dcbd)
    lam = {s.name: float(np.percentile(boot, s.lam_q)) for s in SCENARIOS}
    prep = prepare(ctx)
    base = pd.read_csv(RD.OUT / "route_riders.csv")
    parts = [induced_by_route(ctx, s, lam[s.name], prep) for s in SCENARIOS]
    df = base.set_index("route").join(parts).reset_index()
    for s in SCENARIOS:
        df[f"total_{s.name}"] = df.daily_riders + df[f"induced_{s.name}"]
    df = df.join(floor_split(df.buses_peak, df.buses_for_30min_all_day)[["floor_buses", "demand_buses"]])
    df["riders_per_bus_mid"] = df.total_mid / df.buses_peak.clip(lower=1)
    df["riders_per_bus_km_mid"] = df.total_mid / df.bus_km_per_day.clip(lower=1e-9)
    alloc = compare_allocation(df, prep["svc"])
    s = summarize(df, fit, boot, lam, alloc)
    OUT.mkdir(parents=True, exist_ok=True)
    cols = ["route", "station", "kind", "length_km", "new_people", "daily_riders"] + \
        [f"induced_{x.name}" for x in SCENARIOS] + [f"total_{x.name}" for x in SCENARIOS] + \
        ["people_gaining_mid", "median_eff_dist_m_mid", "buses_peak", "floor_buses", "demand_buses",
         "bus_km_per_day", "riders_per_bus_mid", "riders_per_bus_km_mid", "alpha15_daily_demand"]
    df[cols].sort_values("total_mid", ascending=False).round(3).to_csv(OUT / "route_induced.csv", index=False)
    (OUT / "induced_summary.json").write_text(json.dumps(s, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(s, ensure_ascii=False, indent=1))
    if "--no-docs" not in args:
        from . import p4_induced_docs as DOCS
        for p in DOCS.update_docs(s):
            print("updated", p)


if __name__ == "__main__":
    main()
