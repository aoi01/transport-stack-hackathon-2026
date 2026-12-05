"""tsh.p4_overlap の純粋な関数のテスト（データは読まない）。座標は UTM（メートル）。"""
from __future__ import annotations

import numpy as np
import pytest
from scipy.spatial import cKDTree

from tsh import p4_overlap as O


def test_best_share_returns_most_shared_route_and_share():
    lengths = np.array([100.0, 300.0, 600.0])
    rs = [{"a"}, {"a", "b"}, {"b"}]
    key, share = O.best_share(lengths, rs)
    assert key == "b"
    assert share == pytest.approx(0.9)


def test_best_share_without_routes_or_length():
    assert O.best_share(np.array([100.0]), [set()]) == (None, 0.0)
    assert O.best_share(np.array([0.0]), [{"a"}]) == (None, 0.0)


def test_line_name_merges_up_and_down():
    assert O.line_name("102ADOWN") == "102A"
    assert O.line_name("534UP") == "534"
    assert O.line_name("YMSPLUS") == "YMSPLUS"
    assert O.line_name("UP") == "UP"          # 名前が消えるときは元のまま


def test_to_lines_counts_both_directions_as_one_line():
    lengths = np.array([500.0, 500.0])
    rs = [{"1"}, {"4"}]                       # 行きは下り、帰りは上り
    line_of = {"1": "102A", "4": "102A"}
    assert O.best_share(lengths, rs)[1] == pytest.approx(0.5)
    assert O.best_share(lengths, O.to_lines(rs, line_of)) == ("102A", pytest.approx(1.0))


def test_far_share_counts_stops_beyond_radius():
    stops = np.array([[0.0, 0.0], [1000.0, 0.0], [2000.0, 0.0], [3000.0, 0.0]])
    existing = np.array([[0.0, 300.0], [1000.0, 500.0]])
    assert O.far_share(stops, existing, radius_m=400) == pytest.approx(0.75)
    assert O.far_share(stops, np.empty((0, 2))) == 1.0
    assert O.far_share(np.empty((0, 2)), existing) == 0.0


def test_describe_quantiles_and_histogram():
    d = O.describe([0.0, 0.25, 0.5, 0.75, 1.0], bins=[0.0, 0.5, 1.0])
    assert d["mean"] == pytest.approx(0.5)
    assert d["median"] == pytest.approx(0.5)
    assert (d["q1"], d["q3"]) == (pytest.approx(0.25), pytest.approx(0.75))
    assert d["hist_counts"] == [2, 3]        # numpy: 最後の区間は右端を含む
    assert sum(d["hist_counts"]) == d["n"] == 5


def test_union_people_counts_each_cell_once():
    w = np.array([10.0, 20.0, 30.0, 0.0])
    assert O.union_people(w, [np.array([0, 1]), np.array([1, 2, 3])]) == 60.0
    assert O.union_people(w, []) == 0.0


def test_cap_loss_removes_routes_over_cap_without_double_counting():
    w = np.array([10.0, 20.0, 30.0])
    covers = [np.array([0, 1]), np.array([1, 2]), np.array([2])]
    shares = np.array([0.1, 0.4, 0.6])
    res = {r["max_share"]: r for r in O.cap_loss(shares, w, covers, thresholds=(0.5, 0.3))}
    # 0.5: 3 本目を除く。3 本目のマス 2 は 2 本目もカバーするので失わない
    assert res[0.5]["routes_removed"] == 1 and res[0.5]["newly_served_lost"] == 0
    # 0.3: 2・3 本目を除く。マス 2（30 人）を失う
    assert res[0.3]["routes_removed"] == 2 and res[0.3]["newly_served_lost"] == 30
    assert res[0.3]["lost_%"] == pytest.approx(50.0)


def test_nodes_from_coords_maps_back_to_nodes_and_rejects_far_points():
    ids = np.array(["a", "b", "c"])
    tree = cKDTree(np.array([[0.0, 0.0], [100.0, 0.0], [200.0, 0.0]]))
    assert O.nodes_from_coords(np.array([[0.1, 0.0], [199.9, 0.2]]), tree, ids) == ["a", "c"]
    with pytest.raises(ValueError):
        O.nodes_from_coords(np.array([[50.0, 0.0]]), tree, ids)


def test_net_overlap_summarises_plan_routes():
    routes = [{"cycle_m": 1000.0, "overlap": 0.5, "copy": 0.3, "copy_line": 0.6},
              {"cycle_m": 3000.0, "overlap": 1.0, "copy": 0.5, "copy_line": 0.8}]
    m = O.net_overlap(routes)
    assert m["overlap_any_bus_mean"] == pytest.approx(0.75)
    assert m["route_km_on_roads_without_existing_bus_%"] == pytest.approx(12.5)   # 0.5 km / 4 km
    assert m["copy_of_one_route_max"] == pytest.approx(0.5)
    assert m["copy_of_one_line_both_directions_max"] == pytest.approx(0.8)
    assert m["routes_over_max_copy_both_directions"] == 1
