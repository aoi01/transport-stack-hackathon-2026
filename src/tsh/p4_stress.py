"""問題4: 電気バスの厳しい条件での確認（運行計画は固定して、条件だけ悪くする）。

本番の計画（results/p4 の路線・時間帯ごとの台数・1 周の時間・車庫との回送・駅の端の充電器の上限）をそのまま使い、
tsh.p4_schedule の 1 台ずつの電池の計算をやり直す（python -m tsh.p4_stress → results/p4/stress/）。

  電費 e kWh/km（本番 1.0）: 電池の容量（100 kWh = 1.0 kWh/km で 100 km）と充電器（120 kW）は同じ。p4_schedule は
    電池を「1.0 kWh/km での km」で数えるので、1 周と回送の km に e をかける（= 使う kWh）。航続距離は 100 / e km。
  遅い日 f（所要時間 × f）: 1 周の走る部分（折り返しの待ちを除く）を f 倍にする。台数は同じなので運行間隔が延び、
    1 日の便は減る。

  充電器 kW（本番 120）: 夏の最悪条件への手当てとして 150 kW も見る（EXTRA）。

時間帯ごとの台数は計画のまま（fixed）で、全バスが収まるかを見る。参考として、本番と同じく「需要の少ない時間帯から
台数を減らして休ませれば収まるか」（rescue = p4_schedule.schedule_route）も出す。駅の端の充電器は本番と同じ方法
（上限 4 基を超える駅は路線ごとに使える数を決めて計算し直す。tsh.p4_plan._schedules）。
"""
from __future__ import annotations

import contextlib
import json
import sys
from dataclasses import dataclass, replace

import numpy as np
import pandas as pd

from . import common as C
from . import p4_fleet as F
from . import p4_plan as P
from . import p4_schedule as S

RES = C.RESULTS / "p4"
OUT = RES / "stress"
CONSUMPTIONS = (1.0, 1.1, 1.2, 1.3)
SLOW = (1.0, 1.2)
EXTRA = ((1.2, 1.0, 150.0), (1.3, 1.0, 150.0))     # (電費, 所要時間, 充電器 kW): 夏の最悪条件への手当て


@dataclass(frozen=True)
class RouteInput:
    route: str
    station: str
    kind: str
    cycle_km: float
    buses: int
    depot_km: float
    bands: tuple[S.Band, ...]


# ---------- 計算（データを読まない部分。テストする）----------

@contextlib.contextmanager
def charger_kw(kw: float):
    """p4_schedule._simulate が実行時に読む充電器の kW を、この中だけ差し替える。"""
    old = S.CHARGER_KW
    S.CHARGER_KW = float(kw)
    try:
        yield
    finally:
        S.CHARGER_KW = old


def stressed_bands(bands: tuple[S.Band, ...], kind: str, slow: float,
                   layover: float = P.LAYOVER_MIN) -> tuple[S.Band, ...]:
    """1 周の走る部分を slow 倍（折り返しの待ちは同じ）。台数は同じ。"""
    lay = (1 if kind == "loop" else 2) * layover
    return tuple(replace(b, cycle_min=(b.cycle_min - lay) * slow + lay) for b in bands)


def simulate_route(r: RouteInput, consumption: float, slow: float, max_chargers: int | None = None,
                   rescue: bool = False) -> S.RoutePlan:
    """電費 consumption（kWh/km）と遅さ slow で 1 路線を計算。電池は 1.0 kWh/km の km（= kWh）で数える。"""
    e = consumption / F.CONSUMPTION_KWH_PER_KM
    bands = stressed_bands(r.bands, r.kind, slow)
    if rescue:
        return S.schedule_route(r.cycle_km * e, list(bands), r.buses, station_charge_min=P.LAYOVER_MIN,
                                max_chargers=max_chargers, depot_km=r.depot_km * e)
    return S._simulate(r.cycle_km * e, bands, r.buses, P.LAYOVER_MIN, F.RANGE_KM, max_chargers, r.depot_km * e)


def network(routes: list[RouteInput], consumption: float, slow: float, cap: int | None = P.MAX_CHARGERS_PER_STATION,
            rescue: bool = False) -> dict[str, S.RoutePlan]:
    """本番と同じ充電器の扱い: まず上限なしで計算し、駅の和が cap を超える駅は路線ごとの数を決めて計算し直す。"""
    out = {r.route: simulate_route(r, consumption, slow, None, rescue) for r in routes}
    if cap is None:
        return out
    by = {}
    for r in routes:
        by.setdefault(r.station, []).append(r)
    for rs in by.values():
        if P.station_chargers([out[r.route] for r in rs]) <= cap:
            continue
        allow = P.charger_allowance({r.route: out[r.route].chargers for r in rs}, cap)
        for r in rs:
            out[r.route] = simulate_route(r, consumption, slow, allow[r.route], rescue)
    return out


def summarize(routes: list[RouteInput], plans: dict[str, S.RoutePlan], consumption: float, slow: float,
              cap: int | None = P.MAX_CHARGERS_PER_STATION) -> dict:
    """電池（kWh = 1.0 kWh/km での km）・充電器・運行間隔の集計。
    充電器の kW は S.CHARGER_KW（charger_kw で差し替え）。"""
    lows = np.concatenate([np.asarray(p.bus_min_km_left, float) for p in plans.values()])
    by = {}
    for r in routes:
        by.setdefault(r.station, []).append(plans[r.route])
    ch = {s: P.station_chargers(ps) for s, ps in by.items()}
    base_buses = sum(b.buses * (b.end_min - b.start_min) for r in routes for b in r.bands)
    run_buses = sum(b.buses * (b.end_min - b.start_min) for p in plans.values() for b in p.bands)
    hw = max(b.cycle_min / max(b.buses, 1) for p in plans.values() for b in p.bands)
    low = float(lows.min())
    e = consumption / F.CONSUMPTION_KWH_PER_KM
    return {"consumption_kwh_per_km": consumption, "trip_time_factor": slow, "charger_kw": float(S.CHARGER_KW),
            "range_km_at_this_consumption": round(F.RANGE_KM / e, 1),
            "all_buses_within_range": bool((lows >= 0).all()), "buses_out_of_range": int((lows < 0).sum()),
            "routes_out_of_range": int(sum(not p.ok for p in plans.values())),
            "min_battery_left_kwh": round(low, 1), "min_battery_left_km": round(low / e, 1),
            "chargers_total": int(sum(ch.values())),
            "stations_over_cap": int(sum(v > cap for v in ch.values())) if cap is not None else 0,
            "max_headway_min": round(hw, 1),
            "bus_hours_cut_%": round(100 * (1 - run_buses / max(base_buses, 1)), 2),
            "departures": int(sum(len(p.departures) for p in plans.values()))}


def max_consumption(routes: list[RouteInput], slow: float, lo: float = 1.0, hi: float = 1.5,
                    step: float = 0.01) -> float:
    """lo から step ずつ電費を上げ、全バスが航続距離に収まる最後の値（運行計画は固定）。
    lo で収まらなければ lo − step。"""
    best = lo - step
    for e in np.arange(lo, hi + 1e-9, step):
        if not all(p.ok for p in network(routes, round(float(e), 4), slow).values()):
            break
        best = round(float(e), 4)
    return best


# ---------- 計画を読む ----------

def load_routes(res=RES) -> list[RouteInput]:
    geo = json.loads((res / "feeder_routes.geojson").read_text(encoding="utf-8"))
    props = pd.DataFrame([f["properties"] for f in geo["features"]]).set_index("route")
    tt = pd.read_csv(res / "feeder_timetable.csv")
    ch = pd.read_csv(res / "feeder_charging.csv").set_index("route")
    out = []
    for name, g in tt.groupby("route", sort=False):
        bands = []
        for row in g.itertuples():
            h0, h1 = P.BANDS[row.band]
            bands.append(S.Band(row.band, h0 * 60, h1 * 60, int(row.buses), float(row.cycle_min)))
        out.append(RouteInput(name, props.station[name], props.kind[name], float(props.cycle_km[name]),
                              int(ch.buses[name]), float(ch.depot_km_per_bus_day[name]), tuple(bands)))
    return out


def run() -> pd.DataFrame:
    routes = load_routes()
    rows = []
    cases = [(e, f, F.CHARGER_KW) for e in CONSUMPTIONS for f in SLOW] + list(EXTRA)
    for e, f, kw in cases:
        with charger_kw(kw):
            fixed = summarize(routes, network(routes, e, f), e, f)
            resc = summarize(routes, network(routes, e, f, rescue=True), e, f)
        row = fixed | {f"rescue_{k}": resc[k] for k in ("all_buses_within_range", "min_battery_left_kwh",
                                                        "chargers_total", "bus_hours_cut_%", "max_headway_min")}
        rows.append(row)
        print(json.dumps(row), flush=True)
    return pd.DataFrame(rows)


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    df = run()
    OUT.mkdir(parents=True, exist_ok=True)
    df.to_csv(OUT / "stress.csv", index=False)
    base = df[(df.consumption_kwh_per_km == 1.0) & (df.trip_time_factor == 1.0)
              & (df.charger_kw == F.CHARGER_KW)].iloc[0]
    routes = load_routes()
    limits = {str(f): max_consumption(routes, f) for f in SLOW}
    with charger_kw(150.0):
        limits["1.0_150kW"] = max_consumption(routes, 1.0)
    print("max consumption with every bus in range:", limits, flush=True)
    summary = {
        "method": "production timetable fixed (routes, buses per band, depot runs, 4-charger cap per station end); "
                  "energy per km and trip times made worse; bus-by-bus battery simulation (tsh.p4_schedule)",
        "battery_kwh": F.RANGE_KM * F.CONSUMPTION_KWH_PER_KM, "charger_kw": F.CHARGER_KW,
        "baseline_check": {"min_battery_left_kwh": float(base.min_battery_left_kwh),
                           "chargers_total": int(base.chargers_total)},
        "max_consumption_all_in_range_kwh_per_km": limits,
        "runs": df.to_dict("records"),
        "references": {
            "NREL_Surat_2019": "https://www.nrel.gov/docs/fy19osti/73600.pdf",
            "ICCT_Indore": "https://theicct.org/publication/evidence-from-real-world-operation-of-electric-buses-"
                           "and-waste-collection-trucks-in-indore-india-oct26/"},
    }
    (OUT / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=1, default=float),
                                      encoding="utf-8")


if __name__ == "__main__":
    main()
