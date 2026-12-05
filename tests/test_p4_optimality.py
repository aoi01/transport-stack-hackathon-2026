"""tsh.p4_optimality のテスト（予算つき最大被覆の整数計画と貪欲法の比較）。"""
from __future__ import annotations

import numpy as np
import pytest

from tsh import p4_optimality as O


def _inst(weights, cov, cost, budget, group=None, max_per_group=None):
    group = np.zeros(len(cov), int) if group is None else np.asarray(group)
    return O.Instance(np.asarray(weights, float), [np.asarray(c) for c in cov], np.asarray(cost, int),
                      group, budget, max_per_group)


def test_ilp_beats_ratio_greedy_on_known_instance():
    # 路線 0: 1 台で 6 人（比 6）。路線 1, 2: 各 5 台で 25 人（比 5）。予算 10 台
    # 貪欲法: 0（1 台）→ 1（6 台）まで、2 は入らない → 31 人。最適: 1 + 2 = 50 人
    w = [6] + [1] * 50
    inst = _inst(w, [[0], list(range(1, 26)), list(range(26, 51))], [1, 5, 5], budget=10)
    g = O.greedy_production(inst)
    assert sorted(g) == [0, 1]
    assert O.objective(inst, g) == pytest.approx(31)
    ilp = O.solve_ilp(inst)
    assert sorted(ilp["chosen"]) == [1, 2]
    assert ilp["objective"] == pytest.approx(50)
    assert ilp["optimal"]
    assert ilp["upper_bound"] == pytest.approx(50, rel=1e-6)


def test_objective_counts_each_person_once():
    inst = _inst([1, 2, 3], [[0, 1], [1, 2]], [1, 1], budget=2)
    assert O.objective(inst, [0, 1]) == pytest.approx(6)
    assert O.objective(inst, []) == 0.0


def test_ilp_respects_per_station_limit():
    # 3 路線とも駅 0。1 駅 2 本までなら、重みの大きい 2 本
    inst = _inst([5, 4, 3], [[0], [1], [2]], [1, 1, 1], budget=10, group=[0, 0, 0], max_per_group=2)
    assert sorted(O.solve_ilp(inst)["chosen"]) == [0, 1]
    assert sorted(O.greedy_grouped(inst)) == [0, 1]


def test_ilp_respects_budget_and_overlap():
    # 路線 0 と 1 は同じ人を重ねてカバーする。予算 2 台なら 0 と 2 の組がよい
    inst = _inst([10, 10, 1, 8], [[0, 1], [0, 1, 2], [3]], [1, 1, 1], budget=2)
    ilp = O.solve_ilp(inst)
    assert sorted(ilp["chosen"]) == [0, 2] or sorted(ilp["chosen"]) == [1, 2]
    assert ilp["objective"] >= 28


def test_aggregate_cells_merges_identical_rows_and_drops_zero_weight():
    # マス 0 と 1 は同じ路線の組 {0, 1}、マス 2 は重み 0
    inst = _inst([1, 2, 0, 4], [[0, 1, 2], [0, 1], [3]], [1, 1, 1], budget=3)
    a, w, raw = O.aggregate_cells(inst)
    assert raw == 3
    assert a.shape == (2, 3)
    assert sorted(w.tolist()) == [3.0, 4.0]


def test_grouped_greedy_equals_production_greedy_without_limit():
    rng = np.random.default_rng(0)
    cov = [rng.choice(200, size=int(rng.integers(5, 40)), replace=False) for _ in range(30)]
    inst = _inst(rng.random(200), cov, rng.integers(1, 6, size=30), budget=25)
    assert O.greedy_grouped(inst) == O.greedy_production(inst)


def test_ilp_never_worse_than_greedy_on_random_instances():
    rng = np.random.default_rng(1)
    for _ in range(5):
        cov = [rng.choice(150, size=int(rng.integers(5, 30)), replace=False) for _ in range(20)]
        inst = _inst(rng.random(150), cov, rng.integers(1, 6, size=20), budget=15,
                     group=rng.integers(0, 6, size=20), max_per_group=3)
        ilp = O.solve_ilp(inst)
        assert ilp["optimal"]
        assert ilp["objective"] >= O.objective(inst, O.greedy_grouped(inst)) - 1e-9
        assert inst.cost[ilp["chosen"]].sum() <= inst.budget
