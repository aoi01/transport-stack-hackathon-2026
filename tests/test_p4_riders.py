"""計画の中で利用者を数える部分（tsh.p4_plan._service、tsh.p4_ridership.cells_of_stops）のテスト。データは読まない。"""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest
from scipy.spatial import cKDTree

from tsh import p4_plan as P
from tsh import p4_ridership as RD
from tsh import p4_schedule as S


def test_service_time_weighted_headway_and_speed():
    rt = pd.DataFrame({"route": ["a", "a"], "kind": ["out-and-back"] * 2, "cycle_km": [10.0, 10.0], "hour": [6, 7]})
    bands = {"a": [S.Band("x", 6 * 60, 8 * 60, 2, 30.0), S.Band("y", 8 * 60, 12 * 60, 4, 50.0)]}
    hw, sp = P._service(rt, bands)
    # 間隔 15 分（2 時間）と 12.5 分（4 時間）→ (2 × 15 + 4 × 12.5) / 6
    assert hw["a"] == pytest.approx((2 * 15 + 4 * 12.5) / 6)
    # 速さ: 10 km / (30 − 10) 分 と 10 / (50 − 10)、時間で重み
    assert sp["a"] == pytest.approx((2 * 0.5 + 4 * 0.25) / 6)


def test_service_loop_has_one_layover():
    rt = pd.DataFrame({"route": ["l"], "kind": ["loop"], "cycle_km": [6.0], "hour": [6]})
    _, sp = P._service(rt, {"l": [S.Band("x", 360, 480, 1, 17.0)]})
    assert sp["l"] == pytest.approx(6.0 / 12.0)


def test_cells_of_stops_uses_walk_radius():
    pxy = np.array([[0.0, 0.0], [300.0, 0.0], [700.0, 0.0]])
    base = {"ptree": cKDTree(pxy)}
    cells = RD.cells_of_stops(base, {"r": np.array([[0.0, 0.0]])}, walk_m=400)
    assert cells["r"].tolist() == [0, 1]
    assert RD.cells_of_stops(base, {"r": np.array([[0.0, 0.0]])}, walk_m=800)["r"].tolist() == [0, 1, 2]


def test_strategy_default_fleet_demand_is_riders():
    assert P.Strategy().fleet_demand == "riders"
    assert P.FLEET_ITER == 3
