"""tsh.p4_tradeoff のテスト（カバーと利用者の兼ね合いの ε 制約法）。"""
from __future__ import annotations

import numpy as np
import pytest

from tsh import p4_optimality as O
from tsh import p4_tradeoff as T


def _inst(weights, cov, rho, cost, budget, group=None, rho0=None, max_per_group=None):
    n = len(cov)
    return T.TradeoffInstance(np.asarray(weights, float), [np.asarray(c, int) for c in cov],
                              [np.asarray(r, float) for r in rho],
                              np.zeros(n) if rho0 is None else np.asarray(rho0, float), np.asarray(cost, int),
                              np.zeros(n, int) if group is None else np.asarray(group), budget, max_per_group)


def _small():
    # 路線 0: 人の多いマス（カバー 100 人）だが利用者 5。路線 1: カバー 40 人、利用者 30。路線 2: 路線 1 と同じマス
    # 1 つを共有し、利用者 20。予算 2 台、どれも 1 台
    w = [100, 40, 10]
    cov = [[0], [1, 2], [2]]
    rho = [[5.0], [10.0, 20.0], [20.0]]
    return _inst(w, cov, rho, [1, 1, 1], budget=2)


def test_split_and_assign_counting():
    inst = _small()
    # 路線 1 と 2 がマス 2 を共有: 分けると 10 + 20/2 + 20/2 = 30、割り当てると 10 + max(20, 20) = 30
    assert T.riders_split(inst, [1, 2]) == pytest.approx(30.0)
    assert T.riders_assign(inst, [1, 2]) == pytest.approx(30.0)
    # 利用者が違うと、割り当ては多い方、分けると平均
    inst2 = _inst([1, 1], [[0, 1], [1]], [[1.0, 4.0], [10.0]], [1, 1], 2)
    assert T.riders_split(inst2, [0, 1]) == pytest.approx(1 + 2 + 5)
    assert T.riders_assign(inst2, [0, 1]) == pytest.approx(1 + 10)
    assert T.riders_assign(inst2, [0, 1]) >= T.riders_split(inst2, [0, 1])
    assert T.cover_of(inst2, [0, 1]) == pytest.approx(2)


def test_rho0_is_added():
    inst = _inst([1], [[0]], [[2.0]], [1], 1, rho0=[3.0])
    assert T.riders_split(inst, [0]) == pytest.approx(5.0)
    assert T.riders_assign(inst, [0]) == pytest.approx(5.0)
    assert T.riders_split(inst, []) == 0.0


def test_cover_objective_matches_production_ilp():
    rng = np.random.default_rng(0)
    w = rng.integers(0, 20, 60).astype(float)
    cov = [np.unique(rng.integers(0, 60, 12)) for _ in range(15)]
    rho = [rng.random(len(c)) for c in cov]
    cost = rng.integers(1, 4, 15)
    group = np.arange(15) % 5
    inst = _inst(w, cov, rho, cost, 10, group=group, max_per_group=2)
    ours = T.solve(inst, "cover", mip_rel_gap=0.0)
    prod = O.solve_ilp(O.Instance(w, cov, cost, group, 10, 2), mip_rel_gap=0.0)
    assert ours["cover"] == pytest.approx(prod["objective"])


def test_eps_constraint_trades_cover_for_riders():
    inst = _small()
    cmax = T.solve(inst, "cover", mip_rel_gap=0.0)
    assert sorted(cmax["chosen"]) == [0, 1] and cmax["cover"] == pytest.approx(150)
    rmax = T.solve(inst, "riders", mip_rel_gap=0.0)
    assert rmax["riders_assign"] == pytest.approx(35.0)       # 0 + 1（5 + 30）か 1 + 2（30）より多い
    res = T.solve(inst, "cover", min_riders=35.0, mip_rel_gap=0.0)
    assert res["riders_assign"] >= 35.0 - 1e-6
    assert res["cover"] <= cmax["cover"]
    with pytest.raises(RuntimeError):          # 利用者の最大を超える ε は解が無い
        T.solve(inst, "cover", min_riders=36.0, mip_rel_gap=0.0)


def test_budget_and_group_limits_respected():
    inst = _inst([5, 5, 5], [[0], [1], [2]], [[1.0], [1.0], [1.0]], [1, 1, 1], 3, group=[0, 0, 0],
                 max_per_group=2)
    res = T.solve(inst, "cover", mip_rel_gap=0.0)
    assert len(res["chosen"]) == 2 and res["cover"] == pytest.approx(10)


def test_eps_grid_and_position():
    assert T.eps_grid(0, 9, 4) == pytest.approx([3, 6])
    assert T.eps_grid(5, 5, 10) == []
    assert T.ridership_share(5, 0, 10) == pytest.approx(0.5)
    assert T.ridership_share(-1, 0, 10) == 0.0
    assert T.ridership_share(3, 3, 3) == 0.0


def test_walker_split():
    s = T.walker_split(305, 195)
    assert s["coverage_%"] == pytest.approx(61.0) and s["ridership_%"] == pytest.approx(39.0)


def test_middle_point_picks_closest_to_half():
    pts = [{"point": "cover_max", "ridership_position": 0.0}, {"point": "eps_1", "ridership_position": 0.3},
           {"point": "eps_2", "ridership_position": 0.55}, {"point": "riders_max", "ridership_position": 1.0}]
    assert T.middle_point(pts) == "eps_2"


def test_riders_ilp_between_split_and_cell_assign():
    # マス 0, 1 はどちらも路線 0 と 1 がカバー（同じまとまり）。マスごとに得意な路線が違う
    inst = _inst([1, 1], [[0, 1], [0, 1]], [[5.0, 1.0], [1.0, 5.0]], [1, 1], 2)
    split = T.riders_split(inst, [0, 1])          # (5 + 1 + 1 + 5) / 2 = 6
    ilp = T.riders_ilp(inst, [0, 1])              # まとまりで max(6, 6) = 6
    cell = T.riders_assign(inst, [0, 1])          # 5 + 5 = 10
    assert split == pytest.approx(6) and ilp == pytest.approx(6) and cell == pytest.approx(10)
    res = T.solve(inst, "riders", mip_rel_gap=0.0)
    assert res["riders_ilp"] == pytest.approx(6)
    # 整数計画の最大値をそのまま ε にしても解ける（ε は riders_ilp で測る）
    assert T.solve(inst, "cover", min_riders=res["riders_ilp"] * (1 - 1e-6), mip_rel_gap=0.0)["cover"] == 2


def test_knee_point_is_farthest_from_chord():
    pts = [{"point": "cover_max", "newly_served": 100, "ridership_position": 0.0},
           {"point": "eps_1", "newly_served": 99, "ridership_position": 0.5},
           {"point": "eps_2", "newly_served": 95, "ridership_position": 0.9},
           {"point": "eps_3", "newly_served": 60, "ridership_position": 0.95},
           {"point": "riders_max", "newly_served": 50, "ridership_position": 1.0}]
    assert T.knee_point(pts) == "eps_2"
