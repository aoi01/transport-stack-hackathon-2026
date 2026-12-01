"""tsh.p4_fleet のテスト（本数・台数の配分と充電計画）。"""
from __future__ import annotations

import pandas as pd
import pytest

from tsh import p4_fleet as F


def test_square_root_rule_buses_proportional_to_sqrt_demand_times_cycle():
    r = pd.DataFrame({"route": ["a", "b"], "demand": [400.0, 100.0], "cycle_min": [30.0, 30.0]})
    n = F.allocate_buses(r, fleet=30, min_headway=1, max_headway=1000)
    # √(400·30) : √(100·30) = 2 : 1 → 20 台と 10 台
    assert n.tolist() == [20, 10]
    assert n.sum() == 30


def test_allocation_respects_headway_bounds():
    r = pd.DataFrame({"route": ["a", "b"], "demand": [10_000.0, 1.0], "cycle_min": [40.0, 40.0]})
    n = F.allocate_buses(r, fleet=30, min_headway=5, max_headway=20)
    # a は 5 分間隔の上限（40/5 = 8 台）、b は 20 分間隔の下限（40/20 = 2 台）
    assert n.tolist() == [8, 2]


def test_allocation_raises_when_fleet_cannot_meet_minimum_service():
    r = pd.DataFrame({"route": ["a", "b"], "demand": [1.0, 1.0], "cycle_min": [60.0, 60.0]})
    with pytest.raises(ValueError):
        F.allocate_buses(r, fleet=3, min_headway=5, max_headway=20)     # 最低でも 3 台 × 2 路線が要る


def test_headway_from_buses_and_cycle():
    assert F.headway_min(buses=4, cycle_min=40) == pytest.approx(10.0)


def test_simulate_bus_no_charge_needed_when_within_range():
    # 3 km の路線を 40 分で 1 周 → 16 時間で 24 往復 = 144 km（160 km 以内）
    trips = F.bus_day(route_km=3.0, cycle_min=40, start_h=6, end_h=22, charge=None)
    s = F.simulate(trips, range_km=F.RANGE_KM)
    assert s.km == pytest.approx(3.0 * 2 * 24)
    assert s.min_km_left >= 0
    assert F.plan_charging(route_km=3.0, cycle_min=40).charge_start_min is None


def test_charging_window_keeps_bus_within_range():
    # 1 往復 14 km、40 分 → 16 時間で 24 往復 = 336 km。160 km では足りない
    no = F.simulate(F.bus_day(7.0, 40, 6, 22, charge=None), range_km=160)
    assert no.min_km_left < 0
    plan = F.plan_charging(route_km=7.0, cycle_min=40, start_h=6, end_h=22, range_km=160,
                           window=(11, 16), charger_kw=120)
    assert plan.ok
    assert plan.charge_min > 0 and 11 * 60 <= plan.charge_start_min < 16 * 60
    s = F.simulate(F.bus_day(7.0, 40, 6, 22, charge=(plan.charge_start_min, plan.charge_min)), range_km=160,
                   charger_kw=120)
    assert s.min_km_left >= -1e-9


def test_select_routes_by_people_per_bus_within_budget():
    r = pd.DataFrame({"new_pop": [9000.0, 8000.0, 1000.0, 6000.0], "min_buses": [3, 4, 1, 2]})
    # 1 台あたり: 3000, 2000, 1000, 3000 → 0, 3, 1, 2 の順。予算 9 台: 0(3) + 3(2) + 1(4) = 9
    keep = F.select_routes(r, budget=9)
    assert keep.tolist() == [True, True, False, True]


def test_select_routes_skips_ones_that_do_not_fit_but_tries_smaller():
    r = pd.DataFrame({"new_pop": [10000.0, 9000.0, 500.0], "min_buses": [2, 5, 1]})
    keep = F.select_routes(r, budget=4)
    assert keep.tolist() == [True, False, True]      # 2 本目は入らないが、3 本目は入る
