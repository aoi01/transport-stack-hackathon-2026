"""tsh.p4_candidates のテスト（候補を増やす方法の純粋な関数）。座標は UTM（メートル）で考える。"""
from __future__ import annotations

import networkx as nx
import numpy as np
import pandas as pd
import pytest

from tsh import p4_candidates as CAND
from tsh import p4_routes as R


def _grid() -> nx.DiGraph:
    """3 × 3 の格子（1 辺 1 km、両向き）。節点 (i, j)、駅は (0, 0)。"""
    g = nx.DiGraph()
    for i in range(3):
        for j in range(3):
            for di, dj in ((1, 0), (0, 1)):
                a, b = (i, j), (i + di, j + dj)
                if b[0] < 3 and b[1] < 3:
                    g.add_edge(a, b, length=1000.0)
                    g.add_edge(b, a, length=1000.0)
    return g


def test_simple_path_rejects_u_turns():
    assert CAND.simple_path([1, 2, 3])
    assert not CAND.simple_path([1, 2, 1, 3])


def test_via_round_trips_obey_length_detour_and_no_u_turn():
    g = _grid()
    out = CAND.via_round_trips(g, (0, 0), targets=[(2, 2), (0, 2), (2, 0), (1, 1)], max_m=7000, min_m=1500,
                               max_detour=1.6, max_pairs=50, via_min_m=500)
    assert out
    for path, back in out:
        assert path[0] == (0, 0) and back[-1] == (0, 0) and path[-1] == back[0]
        assert CAND.simple_path(path)
        assert 1500 <= R.path_length(g, path) <= 7000
        assert R.path_length(g, back) <= 7000
        # 経由地を通る道のりは、行き先までの最短の 1.6 倍以下
        best = nx.shortest_path_length(g, (0, 0), path[-1], weight="length")
        assert R.path_length(g, path) <= 1.6 * best + 1e-6


def test_via_round_trips_respect_max_length_and_pair_cap():
    g = _grid()
    # (0, 2) を経由して (2, 0) へは 2 + 4 = 6 km > 最短 2 km × 1.6 なので作らない
    out = CAND.via_round_trips(g, (0, 0), targets=[(0, 2), (2, 0)], max_m=7000, min_m=1500, max_detour=1.6)
    assert out == []
    many = CAND.via_round_trips(g, (0, 0), targets=[(2, 2), (1, 1), (0, 1), (1, 0)], max_pairs=1, via_min_m=500)
    assert len(many) <= 1


def test_via_round_trips_follow_oneway():
    # 0 → 1 → 2 は一方通行、2 → 0 だけが戻れる道
    g = nx.DiGraph()
    g.add_edge(0, 1, length=1000.0)
    g.add_edge(1, 2, length=1000.0)
    g.add_edge(0, 3, length=1000.0)
    g.add_edge(3, 2, length=1500.0)
    g.add_edge(2, 0, length=2000.0)
    out = CAND.via_round_trips(g, 0, targets=[2, 3], max_m=7000, min_m=1500, max_detour=1.6, via_min_m=500)
    assert out == [([0, 3, 2], [2, 0])]
    for path, back in out:
        assert all(g.has_edge(a, b) for a, b in zip(path[:-1], path[1:], strict=True))
        assert all(g.has_edge(a, b) for a, b in zip(back[:-1], back[1:], strict=True))


def test_normalize_scores_clips_to_unit_interval():
    s = CAND.normalize_scores(np.array([0.0, 1.0, 2.0, 100.0]), quantile=0.5)
    assert s[0] == 0.0 and s.max() == 1.0 and s[1] == pytest.approx(0.5)
    assert CAND.normalize_scores(np.zeros(3)).tolist() == [0.0, 0.0, 0.0]


def test_pop_weight_discounts_populated_edges_and_rejects_bad_alpha():
    wf = CAND.pop_weight({(0, 1): 1.0}, 0.5)
    assert wf(0, 1, {"length": 100.0}) == pytest.approx(50.0)
    assert wf(1, 2, {"length": 100.0}) == pytest.approx(100.0)
    with pytest.raises(ValueError):
        CAND.pop_weight({}, 1.0)


def test_weighted_round_trips_take_populated_detour_within_7km():
    # 駅 0 → 行き先 2: 直行 0-2（2 km）と、人の多い道 0-1-2（2.4 km）
    g = nx.DiGraph()
    for a, b, length in ((0, 2, 2000.0), (0, 1, 1200.0), (1, 2, 1200.0)):
        g.add_edge(a, b, length=length)
        g.add_edge(b, a, length=length)
    u = {(0, 1): 1.0, (1, 2): 1.0}
    out = CAND.weighted_round_trips(g, 0, [2], u, alpha=0.5, max_m=7000, min_m=1500)
    assert out == [([0, 1, 2], [2, 0])]          # 帰りは長さの最短経路
    assert CAND.weighted_round_trips(g, 0, [2], u, alpha=0.1, max_m=7000, min_m=1500) == []   # 最短と同じ
    assert CAND.weighted_round_trips(g, 0, [2], u, alpha=0.5, max_m=2200, min_m=1500) == []   # 2.4 km > 上限


def test_edge_unserved_counts_only_unserved_people_near_midpoint():
    g = nx.DiGraph()
    g.add_edge("a", "b", length=1000.0)
    g.add_edge("c", "d", length=1000.0)
    xy = {"a": (0.0, 0.0), "b": (1000.0, 0.0), "c": (0.0, 5000.0), "d": (1000.0, 5000.0)}
    pop = pd.DataFrame({"x": [500.0, 500.0, 500.0], "y": [100.0, 5100.0, 5000.0],
                        "pop": [80.0, 40.0, 1000.0], "served": [False, False, True]})
    u = CAND.edge_unserved(g, xy, pop, radius_m=400)
    assert u[("a", "b")] == pytest.approx(1.0)
    assert 0.0 < u[("c", "d")] < 1.0              # served の 1000 人は数えない


def test_dedupe_keeps_base_and_order():
    assert CAND.dedupe([1, 2], [2, 3, 3, 4]) == [3, 4]
    pairs = [([0, 1], [1, 0]), ([0, 2], [2, 0])]
    assert CAND.dedupe(pairs[:1], pairs + pairs, key=CAND.trip_key) == [pairs[1]]


def test_production_defaults_use_a80_b_c_d_and_old_pool_reachable():
    from tsh import p4_compare as CMP
    from tsh import p4_plan as P
    s = P.Strategy()
    assert (s.n_targets, s.target_spacing_m, s.via, s.via_max_detour, s.via_max_pairs) == (80, 500.0, True, 1.6, 60)
    assert s.pop_alphas == (0.5, 0.8) and (s.loop_targets, s.loop_pairs) == (24, 180)
    assert s.route_speed and s.speed_direction and s.speed_p85 == "buffer"
    old = P.Strategy(**P.CANDIDATES_OFF)
    assert (old.n_targets, old.via, old.pop_alphas, old.loop_targets, old.loop_pairs) == (40, False, (), 12, 60)
    names = {v.name: v for v in CMP.VARIANTS}
    assert {"ours", "max_coverage_only", "no_extra_candidates", "no_route_speed", "previous_main"} <= set(names)
    prev = names["previous_main"]
    assert prev.coverage_slack == 0.0 and not prev.via and not prev.route_speed and prev.speed_p85 == "off"
    # 候補の実験の基準（baseline）は候補を増やす方法がすべてオフ、abcd は本番と同じ候補
    vs = CAND.variants()
    assert not vs["baseline"].via and vs["baseline"].n_targets == 40
    keys = ("n_targets", "target_spacing_m", "via", "via_max_detour", "via_max_pairs", "pop_alphas",
            "loop_targets", "loop_pairs")
    assert all(getattr(vs["abcd"], k) == getattr(s, k) for k in keys)
