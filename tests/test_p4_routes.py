"""tsh.p4_routes のテスト（路線の候補づくりと選び方）。座標は UTM（メートル）で考える。"""
from __future__ import annotations

import networkx as nx
import numpy as np
import pandas as pd
import pytest

from tsh import p4_routes as P


def test_stops_along_path_every_spacing():
    xy = np.array([[0.0, 0.0], [1000.0, 0.0]])
    s = P.stops_along(xy, spacing_m=400)
    np.testing.assert_allclose(s[:, 0], [0, 400, 800, 1000])
    assert (s[:, 1] == 0).all()


def test_coverage_counts_only_new_people():
    pop = pd.DataFrame({"x": [0.0, 1000.0, 5000.0], "y": [0.0, 0.0, 0.0], "pop": [100.0, 50.0, 70.0],
                        "served": [False, True, False]})
    stops = np.array([[0.0, 0.0], [1000.0, 0.0]])
    mask = P.covered(pop, stops, radius_m=400)
    assert mask.tolist() == [True, True, False]
    assert P.new_people(pop, mask) == 100.0        # 1000 m の人はもうバスがあるので数えない


def test_greedy_picks_largest_marginal_gain_and_stops_at_limit():
    pop = pd.DataFrame({"pop": [10.0, 20.0, 30.0, 40.0], "served": [False] * 4})
    masks = [np.array([1, 1, 0, 0], bool),     # 30
             np.array([0, 1, 1, 0], bool),     # 50
             np.array([0, 0, 1, 1], bool)]     # 70
    chosen = P.greedy(pop, masks, max_routes=2)
    # 1 本目は 70（候補 2）。2 本目は候補 0 が +30、候補 1 が +20 → 候補 0
    assert chosen == [2, 0]


def test_greedy_skips_routes_without_gain():
    pop = pd.DataFrame({"pop": [10.0], "served": [False]})
    masks = [np.array([True]), np.array([True])]
    assert P.greedy(pop, masks, max_routes=3) == [0]


def test_overlap_share_with_existing_bus_edges():
    lengths = np.array([100.0, 300.0, 600.0])
    bus = np.array([True, False, True])
    assert P.overlap_share(lengths, bus) == pytest.approx(0.7)


def test_candidate_paths_respect_max_length():
    g = nx.Graph()
    # 一直線の道: 0 - 1 - 2 - 3、各 3 km
    for a in range(3):
        g.add_edge(a, a + 1, length=3000.0)
    paths = P.candidate_paths(g, origin=0, max_m=7000, min_m=1000, targets=[1, 2, 3])
    assert [p[-1] for p in paths] == [1, 2]          # 3 は 9 km なので外す
    assert P.path_length(g, paths[1]) == pytest.approx(6000.0)


def test_copy_share_uses_the_single_most_similar_existing_route():
    lengths = np.array([400.0, 300.0, 300.0])
    # 区間ごとに通る既存の路線。路線 A は 1・2 本目（700 m）、B は 3 本目だけ
    routes_on_edge = [{"A"}, {"A", "B"}, {"B"}]
    assert P.copy_share(lengths, routes_on_edge) == pytest.approx(0.7)
    assert P.copy_share(lengths, [set(), set(), set()]) == 0.0


def test_candidate_loops_within_length_and_closed():
    # 四角の道: 0-1-2-3-0、各 1.5 km → 1 周 6 km
    g = nx.Graph()
    for a, b in ((0, 1), (1, 2), (2, 3), (3, 0)):
        g.add_edge(a, b, length=1500.0)
    loops = P.candidate_loops(g, origin=0, targets=[1, 2, 3], max_m=7000, min_m=3000)
    assert loops, "1 周 6 km の循環が見つかるはず"
    for p in loops:
        assert p[0] == 0 and p[-1] == 0
        assert 3000 <= P.path_length(g, p) <= 7000
    # 7 km を超える組は作らない
    assert P.candidate_loops(g, origin=0, targets=[1, 2, 3], max_m=5000, min_m=3000) == []


def _one_way_square():
    # 駅 0 → 1 → 2 は一方通行（逆は通れない）。帰りは 2 → 3 → 0 の別の道（両方向）
    g = nx.DiGraph()
    g.add_edge(0, 1, length=1000.0)
    g.add_edge(1, 2, length=1000.0)
    for a, b in ((2, 3), (3, 0)):
        g.add_edge(a, b, length=1500.0)
        g.add_edge(b, a, length=1500.0)
    return g


def test_round_trip_returns_by_a_legal_path_on_one_way_streets():
    g = _one_way_square()
    trips = P.candidate_round_trips(g, origin=0, max_m=7000, min_m=1500, targets=[2])
    assert trips == [([0, 1, 2], [2, 3, 0])]
    for out, back in trips:
        full = out + back[1:]
        lengths = np.array([g[a][b]["length"] for a, b in zip(full[:-1], full[1:], strict=True)])
        assert P.wrong_way_m(g, full, lengths) == 0.0
    # 向きを持たない網なら帰りは行きの逆（前の版）。それを向きを持つ網で走ると 2 km が逆走
    ug = g.to_undirected()
    (out, back), = P.candidate_round_trips(ug, origin=0, max_m=7000, min_m=1500, targets=[2])
    assert back == [2, 1, 0]
    full = out + back[1:]
    lengths = np.array([ug[a][b]["length"] for a, b in zip(full[:-1], full[1:], strict=True)])
    assert P.wrong_way_m(g, full, lengths) == pytest.approx(2000.0)


def test_directed_loops_go_the_legal_way_round():
    g = _one_way_square()
    loops = P.candidate_loops(g, origin=0, targets=[1, 2], max_m=7000, min_m=3000)
    assert loops == [[0, 1, 2, 3, 0]]                    # 逆回り（0 → 3 → 2 → 1）は 2 → 1 が通れない
