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
    n = F.allocate_buses(r, fleet=10, min_headway=5, max_headway=20)
    # a は 5 分間隔の上限（40/5 = 8 台）、b は 20 分間隔の下限（40/20 = 2 台）
    assert n.tolist() == [8, 2]
    # 台数が上限の合計（16 台）より多ければ、どの路線も 5 分間隔まで増やす（待ち時間の合計が最小）
    assert F.allocate_buses(r, fleet=30, min_headway=5, max_headway=20).tolist() == [8, 8]


def test_allocation_raises_when_fleet_cannot_meet_minimum_service():
    r = pd.DataFrame({"route": ["a", "b"], "demand": [1.0, 1.0], "cycle_min": [60.0, 60.0]})
    with pytest.raises(ValueError):
        F.allocate_buses(r, fleet=3, min_headway=5, max_headway=20)     # 最低でも 3 台 × 2 路線が要る


def test_headway_from_buses_and_cycle():
    assert F.headway_min(buses=4, cycle_min=40) == pytest.approx(10.0)


def test_select_routes_by_people_per_bus_within_budget():
    r = pd.DataFrame({"new_pop": [9000.0, 8000.0, 1000.0, 6000.0], "min_buses": [3, 4, 1, 2]})
    # 1 台あたり: 3000, 2000, 1000, 3000 → 0, 3, 1, 2 の順。予算 9 台: 0(3) + 3(2) + 1(4) = 9
    keep = F.select_routes(r, budget=9)
    assert keep.tolist() == [True, True, False, True]


def test_select_routes_skips_ones_that_do_not_fit_but_tries_smaller():
    r = pd.DataFrame({"new_pop": [10000.0, 9000.0, 500.0], "min_buses": [2, 5, 1]})
    keep = F.select_routes(r, budget=4)
    assert keep.tolist() == [True, False, True]      # 2 本目は入らないが、3 本目は入る


def test_select_routes_cover_counts_each_person_once():
    import numpy as np
    w = np.array([100.0, 100.0, 100.0, 10.0])
    # a と b は同じ 2 人（0, 1）をカバーする。c は 2 と 3
    cands = [("a", 2, np.array([0, 1])), ("b", 2, np.array([0, 1])), ("c", 2, np.array([2, 3]))]
    keep, gain = F.select_routes_cover(cands, w, budget=6)
    assert keep == ["a", "c"]                 # b は a と同じ人しか増やさないので入れない
    assert gain == {"a": 200.0, "c": 110.0}


def test_select_routes_cover_respects_budget_and_ratio():
    import numpy as np
    w = np.ones(10)
    cands = [("big", 5, np.arange(0, 6)), ("small", 1, np.array([6, 7]))]
    keep, _ = F.select_routes_cover(cands, w, budget=5)
    # 1 台あたり: big 1.2、small 2 → small が先。残り 4 台に big（5 台）は入らない
    assert keep == ["small"]


def test_allocate_buses_never_exceeds_fleet_when_minimum_uses_most_of_it():
    import numpy as np
    rng = np.random.default_rng(0)
    for _ in range(200):
        n = int(rng.integers(3, 40))
        routes = pd.DataFrame({"demand": rng.lognormal(3, 1.5, n), "cycle_min": rng.uniform(25, 120, n)})
        lo = int(np.ceil(routes.cycle_min / F.MAX_HEADWAY).sum())
        fleet = int(lo + rng.integers(0, max(2, lo // 3)))
        out = F.allocate_buses(routes, fleet=fleet)
        assert out.sum() <= fleet
        assert (out >= np.ceil(routes.cycle_min / F.MAX_HEADWAY)).all()
        hi = np.maximum(np.floor(routes.cycle_min / F.MIN_HEADWAY), np.ceil(routes.cycle_min / F.MAX_HEADWAY))
        assert (out <= hi).all()


def test_floor_uses_longest_cycle_of_the_day():
    # 18 時の 1 周は 55 分でも、終日の最大が 65 分なら 30 分間隔に 3 台要る（55 分なら 2 台）
    r = pd.DataFrame({"demand": [1e-6], "cycle_min": [55.0]})
    assert F.allocate_buses(r, fleet=2, max_headway=30).tolist() == [2]
    with pytest.raises(ValueError):
        F.allocate_buses(r.assign(floor_cycle_min=65.0), fleet=2, max_headway=30)
    assert F.allocate_buses(r.assign(floor_cycle_min=65.0), fleet=3, max_headway=30).tolist() == [3]
