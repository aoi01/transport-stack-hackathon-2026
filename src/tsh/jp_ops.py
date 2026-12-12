"""日本版（横浜市）: 選んだ路線の EV 運行（v2）。需要 → 時間帯ごとの台数 → 1 台ずつの時刻表と電池 → 充電器・電力。

デリー版の tsh.p4_schedule（1 台ずつの電池の計算・駅の端の充電器を路線どうしで分ける）をそのまま使う。
日本版では電池を kWh で数える（tsh.p4_schedule の「km」を「kWh」と読みかえ、1 周の電力量・回送の電力量を渡す）。

■ 1 周の電力量（kWh）= Σ 辺 [ 長さ × 平地の電費 + 登り × m g / η_駆動 − 下り × m g × η_回生 ] + 補機（冷暖房）kW × 1 周の時間
  標高は国土地理院の DEM（5 m）を車の道の節点で引く。季節は 春秋・夏・冬 の 3 つ。いちばん厳しい季節で確かめる。
■ 時間帯ごとの台数 n_h = max(⌈1 周 / 間隔の上限_h⌉, ⌈駅へ（または駅から）の乗車_h × 1 周 / (60 × 定員 × 設計乗車率)⌉)
  間隔の上限: 朝夕のピーク（7・8・17・18 時台）20 分、それ以外 30 分。路線の台数 = n_h の最大。
■ 充電: 駅の折り返し（layover）で急速充電、休むバスも駅で充電。1 駅の充電器 ≤ max_chargers 基を、同じ駅の路線どうしで
  順番に使う（tsh.p4_schedule の shared_busy / shared_cap）。夜は車庫で普通充電。
■ 電池の下限: 1 日中、どのバスも SOC ≥ soc_floor（20%）。足りなければ 折り返しを延ばす → 予備の 1 台を足す、の順に直す。
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from . import jp_demand as DM
from . import p4_schedule as S

G = 9.81
SEASONS = ("春秋", "夏", "冬")
PEAK_HOURS = {7, 8, 17, 18}


@dataclass(frozen=True)
class Vehicle:
    """車両の仮定（メーカーの公称ではなく、日本で走っている中型・小型の EV バスの幅に入るように置いた値）。"""
    name: str
    capacity: int              # 定員（座席 + 立ち）
    mass_t: float              # 平均の乗客を含む重さ
    kwh_per_km: float          # 平地・補機なしの電費
    battery_kwh: float
    aux_kw: dict               # 季節 → 冷暖房などの補機の平均の電力
    eta_drive: float = 0.85
    eta_regen: float = 0.50


MIDSIZE = Vehicle("中型EV（9m級）", 55, 10.0, 0.90, 150.0, {"春秋": 1.5, "夏": 5.0, "冬": 6.0})
SMALL = Vehicle("小型EV（7m級）", 30, 6.0, 0.55, 100.0, {"春秋": 1.0, "夏": 3.0, "冬": 3.5})


@dataclass(frozen=True)
class OpsRules:
    soc_floor: float = 0.20
    charger_kw: float = 50.0        # 駅の急速充電器 1 基
    max_chargers: int = 4
    depot_kw: float = 20.0          # 車庫の普通充電器 1 台あたり
    night_h: float = 7.0            # 夜の充電に使える時間（22:30〜5:30）
    design_load: float = 0.8        # 台数を決めるときの乗車率（定員に対する割合）
    peak_headway: float = 20.0
    offpeak_headway: float = 30.0
    max_layover_min: float = 15.0
    start_h: int = 6
    end_h: int = 22
    battery_aging: float = 1.0      # 電池の劣化の感度（0.8 = 8 割に減った電池）


def usable_kwh(v: Vehicle, o: OpsRules) -> float:
    return v.battery_kwh * o.battery_aging * (1 - o.soc_floor)


def edge_energy(length_m: np.ndarray, dz: np.ndarray, v: Vehicle) -> np.ndarray:
    """辺ごとの電力量（kWh、補機を除く）。登りは駆動の効率で割り、下りは回生で一部を戻す。"""
    mg = v.mass_t * 1000 * G / 3.6e6                       # kWh / m
    up = np.maximum(dz, 0.0) * mg / v.eta_drive
    down = np.maximum(-dz, 0.0) * mg * v.eta_regen
    return np.asarray(length_m, float) / 1000 * v.kwh_per_km + up - down


def cycle_energy(edges: list, length: np.ndarray, z_u: np.ndarray, z_v: np.ndarray, cycle_min: float, v: Vehicle,
                 season: str) -> dict:
    """1 周の電力量（季節ごと）と内訳。"""
    e = np.asarray(edges, int)
    dz = z_v[e] - z_u[e]
    drive = float(edge_energy(length[e], dz, v).sum())
    aux = v.aux_kw[season] * cycle_min / 60
    return {"kwh": drive + aux, "drive": drive, "aux": aux, "climb_m": float(np.maximum(dz, 0).sum()),
            "descent_m": float(np.maximum(-dz, 0).sum())}


def band_buses(to_st: np.ndarray, from_st: np.ndarray, cycle_min: float, v: Vehicle, o: OpsRules,
               hours: np.ndarray = DM.HOURS) -> np.ndarray:
    """時間帯ごとの台数（運行間隔の上限と、混む向きの乗車を設計乗車率で運べる数の大きい方）。"""
    out = []
    for h, a, b in zip(hours, to_st, from_st, strict=True):
        cap_hw = o.peak_headway if int(h) in PEAK_HOURS else o.offpeak_headway
        lo = math.ceil(cycle_min / cap_hw - 1e-9)
        need = math.ceil(max(a, b) * cycle_min / (60 * v.capacity * o.design_load) - 1e-9)
        out.append(max(lo, need, 1))
    return np.array(out, int)


def loads(to_st: np.ndarray, from_st: np.ndarray, cycle_min: float, buses: np.ndarray, v: Vehicle) -> np.ndarray:
    """時間帯ごとの、最も混む区間（駅のそば）の 1 便あたりの乗客 ÷ 定員。全員が駅の側の区間を通る。"""
    hw = cycle_min / np.maximum(buses, 1)
    return np.maximum(to_st, from_st) * hw / 60 / v.capacity


@dataclass
class RouteOps:
    rid: str
    station: int
    plan: S.RoutePlan
    season_min_soc: dict
    cycle_kwh: dict
    layover_min: float
    cycle_min: float
    run_min: float
    buses: int
    fixes: list = field(default_factory=list)
    band_need: np.ndarray | None = None
    load_mid: np.ndarray | None = None
    load_high: np.ndarray | None = None


def _bands(buses_h: np.ndarray, cycle_min: float, o: OpsRules) -> list[S.Band]:
    return [S.Band(f"{h}時", h * 60.0, (h + 1) * 60.0, int(n), cycle_min)
            for h, n in zip(range(o.start_h, o.end_h), buses_h, strict=True)]


def simulate_station(routes: list[dict], v_of: dict, o: OpsRules) -> list[RouteOps]:
    """同じ駅の路線を、台数の多い順に 1 本ずつ計算する（駅の端の充電器を先に決めた路線の充電と分ける）。
    routes の要素: rid, station, run_min, cycle_km, edges_energy(季節 → 1 周の走行 kWh), to_st, from_st, to_high, from_high,
    depot_kwh(季節 → 1 日の回送 kWh), layover_min。"""
    out = []
    busy: list[tuple[float, float]] = []
    order = sorted(routes, key=lambda r: -r["buses_hint"])
    n_r = len(order)
    for k, r in enumerate(order):
        v = v_of[r["variant"]]
        top = usable_kwh(v, o)
        fixes = []
        lay = r["layover_min"]
        extra = 0
        while True:
            cyc = r["run_min"] + lay + r["far_turn_min"]
            need = band_buses(r["to_st"], r["from_st"], cyc, v, o)
            n_peak = int(need.max()) + extra
            hw0 = cyc / max(int(need.max()), 1)
            offset = (k * hw0 / n_r) % hw0 if n_r > 1 else 0.0
            plans = {}
            for s in SEASONS:
                e_cycle = r["drive_kwh"][s] + v.aux_kw[s] * cyc / 60
                plans[s] = S.schedule_route(e_cycle, _bands(need, cyc, o), n_peak, station_charge_min=lay,
                                            range_km=top, max_headway=o.offpeak_headway,
                                            band_demand=list(np.maximum(r["to_st"], r["from_st"])),
                                            depot_km=r["depot_kwh"][s], offset_min=offset, shared_busy=busy,
                                            shared_cap=o.max_chargers, charger_kw=o.charger_kw)
            reduced = any(sum(b.buses for b in p.bands) < need.sum() for p in plans.values())
            if all(p.ok for p in plans.values()) and not reduced:
                break
            if lay + 3 <= o.max_layover_min:
                lay += 3
                fixes.append(f"折り返しの充電を {lay:.0f} 分に延ばした")
                continue
            if extra < 2:
                extra += 1
                fixes.append(f"予備の {extra} 台を足した（休むバスが充電する）")
                continue
            fixes.append("直しきれない（電池の下限を割る、または本数を減らす時間帯がある）")
            break
        worst = min(SEASONS, key=lambda s: plans[s].min_km_left)
        plan = plans[worst]
        busy.extend((e.start_min, e.end_min) for e in plan.charge_events)
        cyc = r["run_min"] + lay + r["far_turn_min"]
        bb = np.array([b.buses for b in plan.bands])
        ro = RouteOps(r["rid"], r["station"], plan,
                      {s: o.soc_floor + plans[s].min_km_left / (v.battery_kwh * o.battery_aging) for s in SEASONS},
                      {s: r["drive_kwh"][s] + v.aux_kw[s] * cyc / 60 for s in SEASONS}, lay, cyc, r["run_min"], n_peak,
                      fixes, need, loads(r["to_st"], r["from_st"], cyc, bb, v),
                      loads(r["to_high"], r["from_high"], cyc, bb, v))
        ro.worst_season = worst
        ro.plans = plans
        out.append(ro)
    return out


def concurrency(events: list[tuple[float, float]], t0: float, t1: float, step: float = 1.0) -> np.ndarray:
    """時刻ごとの同時に充電しているバスの数（step 分きざみ）。"""
    t = np.arange(t0, t1, step)
    c = np.zeros(len(t), int)
    for a, b in events:
        c += (t >= a - 1e-9) & (t < b - 1e-9)
    return c


def soc_trace(plan: S.RoutePlan, bus: int, run_min: float, e_cycle: float, battery: float, floor: float,
              depot_kwh: float) -> list[list[float]]:
    """1 台の 1 日の電池（時刻 分, SOC %）の折れ線。発車 → 駅に戻る（走行で減る）→ 充電（増える）。
    朝は車庫で満充電し、駅まで回送した後から始まり、夜は駅から車庫へ回送した後で終わる。"""
    top = battery * (1 - floor)
    pct = lambda x: round(100.0 * (floor + x / battery), 1)  # noqa: E731
    items = [(t, 0, None) for b, t in plan.departures if b == bus]
    items += [(e.start_min, 1, e) for e in plan.charge_events if e.bus == bus]
    items.sort(key=lambda x: (x[0], x[1]))
    if not items:
        return []
    soc = top - depot_kwh / 2
    pts = [[items[0][0] - 15, pct(top)], [items[0][0], pct(soc)]]
    last = items[0][0]
    for t, kind, e in items:
        if kind == 0:
            pts.append([t, pct(soc)])
            soc -= e_cycle
            pts.append([t + run_min, pct(soc)])
            last = t + run_min
        else:
            soc = e.km_before
            pts += [[e.start_min, pct(soc)], [e.end_min, pct(e.km_after)]]
            soc = e.km_after
            last = e.end_min
    pts.append([last + 15, pct(soc - depot_kwh / 2)])
    return [[round(a, 1), b] for a, b in pts]
