"""問題4: 本数・台数の配分と、電気バスの充電計画。

■ 台数の配分（平方根の法則）
  路線 r の利用者（1 時間あたり）d_r、1 周（往復 + 折り返し）の時間 C_r、1 時間の本数 f_r、全体の台数 N。
  待ち時間の合計 W = Σ d_r / (2 f_r)（平均の待ちは運行間隔の半分）を、台数の制約 Σ f_r C_r = N のもとで最小にする。
  ラグランジュ: d_r / (2 f_r²) = λ C_r  →  f_r = √(d_r / (2λ C_r))、
  台数 N_r = f_r C_r ∝ √(d_r C_r)。
  つまり利用者が 4 倍なら本数は 2 倍（客の少ない路線に高頻度の便を出さない）。運行間隔を [min, max] 分に収め、
  収まらない路線は端に固定して、残りの台数で同じ式を解き直す。台数は整数に丸め、余りは大きい順に配る。

■ 充電（要項 2.1「バスの性能・車庫・充電器は適当に仮定」）
  RANGE_KM: 満充電から使える距離（エアコン込み、2 割の余裕を残す）。CONSUMPTION_KWH_PER_KM: 電費。
  充電器 CHARGER_KW は駅の端（折り返し）に置く。夜は車庫で満充電。1 日の走行が RANGE_KM を超えるバスは、
  本数を減らす昼（WINDOW）に 1 回、必要な分だけ充電する。
  1 台ずつ 1 日を計算して、残りの距離が 0 を下回らないか確かめる。
"""
from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np
import pandas as pd

RANGE_KM = 160.0
CONSUMPTION_KWH_PER_KM = 1.0
CHARGER_KW = 120.0
WINDOW = (11, 16)
MIN_HEADWAY = 5.0
MAX_HEADWAY = 20.0


def headway_min(buses: int, cycle_min: float) -> float:
    return cycle_min / buses


def allocate_buses(routes: pd.DataFrame, fleet: int, min_headway: float = MIN_HEADWAY,
                   max_headway: float = MAX_HEADWAY) -> pd.Series:
    """路線ごとの台数（routes の並び）。routes: demand（1 時間の利用者）, cycle_min（1 周の分）。"""
    d = routes.demand.to_numpy(float)
    c = routes.cycle_min.to_numpy(float)
    lo = np.ceil(c / max_headway)            # 間隔を max_headway 以下にするのに要る台数
    hi = np.floor(c / min_headway)           # 間隔を min_headway より短くしない上限
    if lo.sum() > fleet:
        raise ValueError(f"最低限の運行（{max_headway} 分間隔）に {int(lo.sum())} 台要るが、台数は {fleet}")
    w = np.sqrt(np.maximum(d, 1e-9) * c)
    fixed = np.full(len(d), np.nan)
    share = lo.copy()
    for _ in range(len(d) + 1):
        free = np.isnan(fixed)
        if not free.any():
            break
        left = fleet - np.nansum(fixed)
        share = np.where(free, w / w[free].sum() * left, fixed)
        over, under = free & (share > hi), free & (share < lo)
        if not over.any() and not under.any():
            break
        fixed[over], fixed[under] = hi[over], lo[under]
    share = np.where(np.isnan(fixed), share, fixed)
    # 端に固定した路線はそのまま。余りは端に固定していない路線に、端数の大きい順に配る（台数は上限なので余ってもよい）
    n = np.floor(share + 1e-9).astype(int)
    rest = int(round(share.sum() - n.sum()))
    for i in np.argsort(-(share - n)):
        if rest <= 0:
            break
        if np.isnan(fixed[i]) and n[i] < hi[i]:
            n[i] += 1
            rest -= 1
    return pd.Series(n, index=routes.index)


@dataclass(frozen=True)
class DayResult:
    km: float
    min_km_left: float


@dataclass(frozen=True)
class BusDay:
    """1 台の 1 日。blocks: (始まりの分, 長さの分, 'run' か 'charge')。run 1 回 = 1 往復 = lap_km。"""
    lap_km: float
    blocks: tuple[tuple[float, float, str], ...]


def bus_day(route_km: float, cycle_min: float, start_h: float, end_h: float,
            charge: tuple[float, float] | None) -> BusDay:
    """start_h〜end_h に往復を繰り返す。charge = (始まりの分, 長さの分) なら、その時刻のあとの折り返しで充電する。"""
    t, out = start_h * 60.0, []
    cs, cm = charge if charge else (None, 0.0)
    while t + cycle_min <= end_h * 60.0 + 1e-9:
        if cs is not None and t >= cs and cm > 0:
            out.append((t, cm, "charge"))
            t += cm
            cs = None
            continue
        out.append((t, cycle_min, "run"))
        t += cycle_min
    return BusDay(lap_km=route_km * 2, blocks=tuple(out))


def simulate(day: BusDay, range_km: float = RANGE_KM, charger_kw: float = CHARGER_KW) -> DayResult:
    """1 日を順に計算し、走った距離と、いちばん減ったときの残りの距離（km）。"""
    left, low, total = range_km, range_km, 0.0
    km_per_min = charger_kw / CONSUMPTION_KWH_PER_KM / 60.0
    for _, minutes, kind in day.blocks:
        if kind == "run":
            left -= day.lap_km
            total += day.lap_km
            low = min(low, left)
        else:
            left = min(range_km, left + minutes * km_per_min)
    return DayResult(km=total, min_km_left=low)


@dataclass(frozen=True)
class ChargePlan:
    ok: bool
    daily_km: float
    charge_start_min: float | None
    charge_min: float


def plan_charging(route_km: float, cycle_min: float, start_h: float = 6, end_h: float = 22,
                  range_km: float = RANGE_KM, window: tuple[int, int] = WINDOW,
                  charger_kw: float = CHARGER_KW) -> ChargePlan:
    """昼の窓の中で、残りの距離が 0 を下回らない最短の充電（開始と長さ）を探す。要らなければ充電なし。"""
    base = simulate(bus_day(route_km, cycle_min, start_h, end_h, None), range_km, charger_kw)
    if base.min_km_left >= 0:
        return ChargePlan(True, base.km, None, 0.0)
    km_per_min = charger_kw / CONSUMPTION_KWH_PER_KM / 60.0
    need = math.ceil(-base.min_km_left / km_per_min / 5) * 5         # 5 分単位
    for minutes in range(int(need), int((window[1] - window[0]) * 60) + 1, 5):
        for start in range(window[0] * 60, window[1] * 60, 5):
            day = bus_day(route_km, cycle_min, start_h, end_h, (float(start), float(minutes)))
            s = simulate(day, range_km, charger_kw)
            if s.min_km_left >= 0:
                return ChargePlan(True, s.km, float(start), float(minutes))
    return ChargePlan(False, base.km, None, 0.0)


def select_routes(routes: pd.DataFrame, budget: int) -> pd.Series:
    """台数の予算の中で、新しくカバーする人 ÷ 最低限の台数 の大きい路線から入れる（ナップサックの貪欲法）。
    routes: new_pop, min_buses（最も長い間隔で走らせるのに要る台数）。入らない路線は飛ばして次を試す。"""
    ratio = routes.new_pop / routes.min_buses.clip(lower=1)
    keep = pd.Series(False, index=routes.index)
    used = 0
    for i in ratio.sort_values(ascending=False, kind="stable").index:
        need = int(routes.min_buses[i])
        if used + need <= budget:
            keep[i] = True
            used += need
    return keep
