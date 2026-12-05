"""問題4: 計画の中で、路線ごとの 1 日の利用者（既存の乗りかえ + 増える分）を数える。

tsh.p4_plan が台数を配る需要に使う（Strategy.fleet_demand = "riders"）。results/p4 は読まず、計画の路線
（バス停の UTM 座標）と運行間隔をそのまま受け取る。式は tsh.p4_ridership（既存）と tsh.p4_induced（増える分）と同じ:

  既存 R_r = Σ_c pop_c w_rc u_s (1 − p_walk(d_c)) φ 1[遠回りでない] × S_s
  増える ΔR_r = Σ_c pop_c w_rc u_s / ḡ_s max(g(d_eff) − g(d_c), 0) × S_s   （中央の重みと λ）

増える分は運行間隔（待ち）に依存するので、台数 → 利用者 → 台数 を繰り返す（tsh.p4_plan.build）。
人口・駅・距離の減衰の推定（ブートストラップ）は路線によらないので、1 回だけ計算してとっておく（plan_base）。
"""
from __future__ import annotations

import functools

import numpy as np
import pandas as pd

from . import p4_induced as IN
from . import p4_ridership as RD

SCENARIO = next(s for s in IN.SCENARIOS if s.name == "mid")


@functools.lru_cache(maxsize=1)
def plan_base() -> dict:
    """路線によらない材料: 人口・駅（tsh.p4_ridership.load_base）、λ（中央）、駅の ḡ、運行時間の割合、
    駅の時間ごとの向きの割合（駅へ・駅から）。"""
    base = RD.load_base()
    P, D, mid, dcbd = IN.decay_inputs(base)
    boot = IN.bootstrap_lambda(P, D, mid, dcbd)
    lam = float(np.percentile(boot, SCENARIO.lam_q))
    sid = IN.station_ids(base)
    ent, ext = RD.station_hourly(list(sid.values()))
    split = {s: RD.hourly_split(ent[s], ext[s]) for s in sid.values()}
    return base | {"lam": lam, "gbar": IN.station_gbar(base, lam), "sid": sid, "split": split,
                   "svc_share": {s: float(x.to_numpy().sum()) for s, x in split.items()}}


def daily_riders(routes: pd.DataFrame, stops_utm: dict[str, np.ndarray], headway: pd.Series, speed: pd.Series,
                 walk_m: float = RD.WALK_M) -> pd.DataFrame:
    """路線ごとの 1 日（運行時間）の利用者。routes: route, station, kind, length_km。
    headway: 路線 → 時間で重みをつけた平均の運行間隔（分）、speed: 路線 → 平均の速さ（km/分）。
    返り値: index = route、列 existing, induced, total。"""
    b = plan_base()
    cells = RD.cells_of_stops(b, stops_utm, walk_m)
    new_cells = {r: c[b["unserved"][c]] for r, c in cells.items()}
    wt = RD.cover_weights(new_cells)
    rows = []
    for r in routes.itertuples():
        s = b["sid"][r.station]
        c, sx = new_cells[r.route], IN.station_xy(b, s)
        pot, _ = RD._potential(b, c, wt[r.route], sx, float(b["u"][s]), RD.FEEDER_CAPTURE)
        geo = IN.route_cells(b, stops_utm[r.route], r.kind, r.length_km, sx, c)
        x, _ = IN.induced_cells(b, s, c, wt[r.route], geo, float(headway[r.route]), float(speed[r.route]),
                                SCENARIO, b["lam"], float(b["gbar"].get(s, 0.0)))
        share = b["svc_share"][s]
        rows.append({"route": r.route, "existing": pot * share, "induced": float(x.sum()) * share})
    out = pd.DataFrame(rows).set_index("route")
    return out.assign(total=out.existing + out.induced)


def hourly_one_way(total: float, station_name: str) -> pd.Series:
    """路線の 1 日の利用者 total を、駅の入場・出場の時間の形で割り振った、多い方の向きの 1 時間の乗車
    （index = 時）。"""
    b = plan_base()
    x = b["split"][b["sid"][station_name]]
    tot = float(x.to_numpy().sum())
    return x.max(axis=1) * (total / tot if tot > 0 else 0.0)
