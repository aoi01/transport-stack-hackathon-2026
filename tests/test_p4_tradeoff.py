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


def test_two_stage_keeps_coverage_and_maximises_riders():
    # 路線 0: 100 人・利用者 1。路線 1: 99 人・利用者 10。路線 2: 50 人・利用者 50。予算 1 台
    inst = _inst([100, 99, 50], [[0], [1], [2]], [[1.0], [10.0], [50.0]], [1, 1, 1], 1)
    r0 = T.two_stage(inst, 0.0, mip_rel_gap=0.0)
    assert r0["chosen"] == [0] and r0["cover_max"] == pytest.approx(100)
    r1 = T.two_stage(inst, 0.02, mip_rel_gap=0.0)            # 98 人以上を保つ → 路線 1（利用者 10）
    assert r1["chosen"] == [1] and r1["cover"] >= 98
    r2 = T.two_stage(inst, 0.6, mip_rel_gap=0.0)             # 40 人以上 → 路線 2（利用者 50）
    assert r2["chosen"] == [2]


def test_instance_from_puts_outside_cells_into_rho0():
    w = np.array([5.0, 0.0, 3.0])
    cands = [("a #1", 2, np.array([0, 1]), 0), ("b #1", 1, np.array([2]), 1)]
    riders = [{"rcells": np.array([0, 1]), "rho": np.array([1.5, 0.5])},
              {"rcells": np.array([2]), "rho": np.array([2.0])}]
    inst = T.instance_from(w, cands, riders, budget=3)
    assert [list(c) for c in inst.cov] == [[0], [2]]          # 重み 0 のマスはカバーの数に入れない
    assert inst.rho0 == pytest.approx([0.5, 0.0])              # その利用者は路線ごとの定数
    assert list(inst.cost) == [2, 1] and list(inst.group) == [0, 1]
    assert T.riders_split(inst, [0, 1]) == pytest.approx(4.0)


def test_strategy_default_slack_and_old_rule_kept():
    from tsh import p4_compare as CMP
    from tsh import p4_plan as P
    assert P.Strategy().coverage_slack == pytest.approx(0.0025)
    old = next(s for s in CMP.VARIANTS if s.name == "max_coverage_only")
    assert old.coverage_slack == 0.0 and old.select == "ilp"


def test_soft_cover_gives_same_choice_as_hard_constraint():
    inst = _inst([100, 99, 50], [[0], [1], [2]], [[1.0], [10.0], [50.0]], [1, 1, 1], 1)
    for min_cover, want in ((98, [1]), (40, [2]), (100, [0])):
        hard = T.solve(inst, "riders", min_cover=min_cover, mip_rel_gap=0.0)
        soft = T.solve(inst, "riders", min_cover=min_cover, mip_rel_gap=0.0, soft_cover=True)
        assert hard["chosen"] == soft["chosen"] == want
        assert soft["soft_cover"] and soft["cover_shortfall"] == pytest.approx(0.0)
    # 満たせない下限でも解は返る（足りない分を報告する）
    r = T.solve(inst, "riders", min_cover=150, mip_rel_gap=0.0, soft_cover=True)
    assert r["chosen"] == [0] and r["cover_shortfall"] == pytest.approx(50.0)


def test_two_stage_falls_back_to_soft_cover(monkeypatch):
    inst = _inst([100, 99, 50], [[0], [1], [2]], [[1.0], [10.0], [50.0]], [1, 1, 1], 1)
    real = T.solve

    def flaky(*a, **k):
        if k.get("min_cover") is not None and not k.get("soft_cover"):
            raise RuntimeError("time limit")
        return real(*a, **k)
    monkeypatch.setattr(T, "solve", flaky)
    r = T.two_stage(inst, 0.02, mip_rel_gap=0.0)
    assert r["chosen"] == [1] and r["soft_cover"] and r["second_stage_fallback"] is False


def test_prune_for_cover_drops_only_routes_that_cannot_reach_min_cover():
    # 予算 1 台: 路線 0 だけでカバー 100、路線 1 は 40、路線 2 は 10。カバー ≥ 50 の解に入りうるのは路線 0 だけ
    inst = _inst([100, 40, 10], [[0], [1], [2]], [[1.0], [5.0], [9.0]], [1, 1, 1], budget=1)
    z_lp, d = T.cover_lp_reduced_costs(inst)
    assert z_lp == pytest.approx(100.0)
    # 被約費用は双対の選び方（退化）で小さめに出ることがあるが、外すのは「入りえない」路線だけ（厳密）
    assert (d >= 0).all() and d[0] == pytest.approx(0.0)
    assert 0 in T.prune_for_cover(inst, 50.0).tolist()
    assert {0, 1} <= set(T.prune_for_cover(inst, 30.0).tolist())
    # LP の最適値を超えるカバーは誰にも届かないので、すべて外れる
    assert T.prune_for_cover(inst, 101.0).tolist() == []
    # 外した後の 2 段目は、外さないで解いた答えと同じ（番号は元の並びで返る）
    r = T.two_stage(inst, 0.65, mip_rel_gap=0.0)             # カバー ≥ 35 → 路線 1（利用者 5）
    assert r["chosen"] == [1] and r["candidates_second_stage"] >= 2 and r["second_stage_fallback"] is False


def test_subset_keeps_weights_and_budget():
    inst = _small()
    sub = T.subset(inst, np.array([2, 0]))
    assert [c.tolist() for c in sub.cov] == [[2], [0]] and sub.budget == inst.budget
    assert sub.weights is inst.weights


def test_two_stage_cached_reuses_answer(tmp_path):
    inst = _small()
    a = T.two_stage_cached(inst, 0.02, mip_rel_gap=0.0, cache_dir=tmp_path)
    b = T.two_stage_cached(inst, 0.02, mip_rel_gap=0.0, cache_dir=tmp_path)
    assert a["cached"] is False and b["cached"] is True and a["chosen"] == b["chosen"]
    c = T.two_stage_cached(inst, 0.6, mip_rel_gap=0.0, cache_dir=tmp_path)     # 違う slack は別の答え
    assert c["cached"] is False and len(list(tmp_path.glob("*.json"))) == 2
