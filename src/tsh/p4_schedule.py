"""問題4: 路線ごとの時刻表と、電気バスの 1 台ずつの電池の計算・充電計画。

■ 時間帯ごとの台数（平方根の法則を時間にも使う）
  ピークと同じ λ を使うと、時間帯 b の台数 n_b = n_peak × √(d_b C_b / (d_peak C_peak))。
  運行間隔を max_headway 分以下にする台数を下限、路線のバスの数（ピークの台数）を上限にする。
  客の少ない昼は台数が減り、休むバスが充電にまわる（前の版は昼の本数がピークより多くなっていた）。

■ 配車と電池（1 台ずつ、1 日を時間帯ごとに計算する）
  - 各時間帯の始まりに、電池の残りが多いバスから n_b 台を走らせ、残りは駅の端で休んで充電する
  - 走るバスは 1 周ごとに cycle_km を使い、駅の端の折り返しで station_charge_min 分充電する
  - 充電器 CHARGER_KW（1 分で CHARGER_KW / 60 km 分）。満充電（RANGE_KM）を超えては貯まらない
  - どれかのバスの残りが 0 を下回るなら、需要の少ない時間帯から 1 台ずつ減らして休ませる（間隔の上限まで）。
    それでも足りなければ ok = False
  - 充電器の数 = 各時間帯で、折り返しで充電中のバス（n_b × station_charge_min / C_b）と、休むバスの充電の分数の
    合計 ÷ 時間帯の長さ（順番に使う）の和の最大
"""
from __future__ import annotations

import math
from dataclasses import dataclass, replace

from .p4_fleet import CHARGER_KW, CONSUMPTION_KWH_PER_KM, MAX_HEADWAY, RANGE_KM


@dataclass(frozen=True)
class Band:
    name: str
    start_min: float
    end_min: float
    buses: int
    cycle_min: float


@dataclass(frozen=True)
class RoutePlan:
    ok: bool
    bands: tuple[Band, ...]
    departures: tuple[tuple[int, float], ...]     # (バスの番号, 駅を出る時刻・0 時からの分)
    min_km_left: float
    km_per_bus: tuple[float, ...]
    chargers: int


def band_buses(n_peak: int, d_peak: float, c_peak: float, d_band: float, c_band: float,
               max_headway: float = MAX_HEADWAY) -> int:
    lo = math.ceil(c_band / max_headway)
    ratio = math.sqrt(max(d_band, 0.0) * c_band / max(d_peak * c_peak, 1e-9))
    return int(min(max(round(n_peak * ratio), lo), max(n_peak, lo)))


def _simulate(cycle_km: float, bands: tuple[Band, ...], buses: int, station_charge_min: float,
              range_km: float) -> RoutePlan:
    rate = CHARGER_KW / CONSUMPTION_KWH_PER_KM / 60.0
    soc = [range_km] * buses
    km = [0.0] * buses
    low = range_km
    deps: list[tuple[int, float]] = []
    chargers = 0
    free_at = [0.0] * buses                                       # 駅に戻ってくる時刻
    for b in bands:
        n = min(b.buses, buses)
        # 走らせるバス: 早く駅に戻るバス（時間帯の始まりに駅にいるバスは同じ扱い）から、その中で電池の多い順。
        # 駅にいるバスだけから選ぶと、全部が走っている時間帯の境目で、選んだバスが戻るまで空白ができる
        order = sorted(range(buses), key=lambda i: (max(free_at[i], b.start_min), -soc[i]))
        active, idle = order[:n], order[n:]
        length = b.end_min - b.start_min
        head = b.cycle_min / n if n else length
        # 発車時刻を等間隔に決め、その時刻に駅にいる走らせるバスのうち電池の多いものを出す。
        # 時間帯の終わりより前に出る便は出す（1 周が次の時間帯にまたがってもよい）
        t = b.start_min
        while n and t < b.end_min - 1e-9:
            ready = [i for i in active if free_at[i] <= t + 1e-9]
            if not ready:                       # 前の時間帯の便から戻っていない → 最初に戻るバスを待つ
                t = min(free_at[i] for i in active)
                continue
            bus = max(ready, key=lambda i: soc[i])
            deps.append((bus, t))
            soc[bus] -= cycle_km
            km[bus] += cycle_km
            low = min(low, soc[bus])
            soc[bus] = min(range_km, soc[bus] + station_charge_min * rate)
            free_at[bus] = t + b.cycle_min
            t += head
        # 休むバスは、駅に戻ってから満充電まで充電する。充電器は順番に使うので、要る数 = 充電の分数の合計 ÷ 時間帯の長さ
        idle_min = 0.0
        for bus in idle:
            avail = max(0.0, b.end_min - max(b.start_min, free_at[bus]))
            need = min((range_km - soc[bus]) / rate, avail)
            idle_min += need
            soc[bus] = min(range_km, soc[bus] + need * rate)
        at_layover = math.ceil(n * station_charge_min / b.cycle_min) if station_charge_min > 0 else 0
        chargers = max(chargers, at_layover + math.ceil(idle_min / length - 1e-9))
    deps.sort(key=lambda d: d[1])
    return RoutePlan(low >= 0, bands, tuple(deps), low, tuple(km), chargers)


def schedule_route(cycle_km: float, bands: list[Band], buses: int, station_charge_min: float = 5.0,
                   range_km: float = RANGE_KM, max_headway: float = MAX_HEADWAY,
                   band_demand: list[float] | None = None) -> RoutePlan:
    """路線の 1 日の時刻表と電池の計算。電池が足りなければ、需要の少ない時間帯から台数を減らす。"""
    cur = tuple(bands)
    demand = band_demand if band_demand is not None else [b.buses / max(b.cycle_min, 1) for b in bands]
    plan = _simulate(cycle_km, cur, buses, station_charge_min, range_km)
    while not plan.ok:
        lo = [math.ceil(b.cycle_min / max_headway) for b in cur]
        can = [i for i, b in enumerate(cur) if b.buses > lo[i]]
        if not can:
            return plan
        i = min(can, key=lambda j: demand[j] / cur[j].buses)     # 1 台あたりの需要が最も小さい時間帯から
        cur = cur[:i] + (replace(cur[i], buses=cur[i].buses - 1),) + cur[i + 1:]
        plan = _simulate(cycle_km, cur, buses, station_charge_min, range_km)
    return plan
