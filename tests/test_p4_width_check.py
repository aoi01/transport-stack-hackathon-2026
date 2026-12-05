"""tsh.p4_width_check のテスト（路線と道の対応・標本の選び方・タイルと物差しの幾何）。ネットワークは使わない。"""
from __future__ import annotations

import math

import geopandas as gpd
import numpy as np
import pandas as pd
import pytest
from scipy.spatial import cKDTree
from shapely.geometry import LineString

from tsh import p4_width_check as W


def _roads() -> gpd.GeoDataFrame:
    # 節点 1(0,0) - 2(100,0) - 3(100,100)。1-2 は 2 本（短い方が使われる）、2-3 は不可の道だけ
    return gpd.GeoDataFrame({
        "u": [1, 2, 1, 2], "v": [2, 1, 2, 3], "length": [100.0, 100.0, 120.0, 100.0],
        "eligible": [True, True, True, False], "reason": ["bus_gps", "bus_gps", "pwd", "osm_minor"]},
        geometry=[LineString([(0, 0), (100, 0)]), LineString([(100, 0), (0, 0)]),
                  LineString([(0, 0), (50, 10), (100, 0)]), LineString([(100, 0), (100, 100)])], crs=W.UTM)


def test_densify_splits_into_steps():
    p = W.densify(np.array([[0, 0], [25, 0]]), step=10)
    assert len(p) == 3
    assert p.len_m.sum() == pytest.approx(25)
    assert p.x.tolist() == pytest.approx([25 / 6, 12.5, 125 / 6])
    assert p.angle.unique().tolist() == [0.0]


def test_angle_diff_ignores_direction():
    assert W.angle_diff(0, 180) == pytest.approx(0)
    assert W.angle_diff(10, 100) == pytest.approx(90)
    assert W.angle_diff(-170, 20) == pytest.approx(10)


def test_edge_index_takes_shortest_eligible_and_matches_route():
    best, ids, xy = W.edge_index(_roads())
    assert best[frozenset((1, 2))] == 0            # 長さ 100 の方
    assert frozenset((2, 3)) not in best           # 不可の道は網に無い
    route = np.array([[0.05, 0.0], [100.0, 0.02], [100.0, 100.0]])
    assert W.match_route(route, best, ids, cKDTree(xy)) == [0, -1]


def test_match_routes_lengths_and_unmatched():
    routes = gpd.GeoDataFrame({"route": ["A"]}, geometry=[LineString([(0, 0), (100, 0), (100, 50)])], crs=W.UTM)
    p = W.match_routes(routes, _roads())
    km = W.route_reason_km(p)
    assert km.loc["A", "bus_gps"] == pytest.approx(0.1)
    assert km.loc["A", "unmatched"] == pytest.approx(0.05)
    assert km.loc["A", "total"] == pytest.approx(0.15)


def test_sample_points_quota_seed_and_gap():
    pieces = pd.DataFrame({"x": np.arange(0, 10000, 10.0), "y": 0.0, "len_m": 10.0,
                           "reason": ["a"] * 500 + ["b"] * 500})
    s1 = W.sample_points(pieces, {"a": 5, "b": 3, "c": 2}, seed=1, min_gap=300)
    s2 = W.sample_points(pieces, {"a": 5, "b": 3, "c": 2}, seed=1, min_gap=300)
    assert s1.reason.value_counts().to_dict() == {"a": 5, "b": 3}     # c は無いので選ばない
    pd.testing.assert_frame_equal(s1, s2)                              # 種が同じなら同じ標本
    xs = np.sort(s1.x.to_numpy())
    assert np.diff(xs).min() >= 300


def test_sample_points_returns_what_exists_when_short():
    pieces = pd.DataFrame({"x": [0.0, 50.0, 1000.0], "y": 0.0, "len_m": 10.0, "reason": "a"})
    s = W.sample_points(pieces, {"a": 5}, seed=0, min_gap=300)
    assert len(s) == 2                                                 # 0 と 50 は近すぎて片方だけ


def test_meters_per_pixel_and_pixel_coords():
    assert W.meters_per_pixel(0, 0) == pytest.approx(156543.03, rel=1e-5)
    assert W.meters_per_pixel(60, 19) == pytest.approx(156543.03 / 2 ** 19 / 2, rel=1e-5)
    assert W.lonlat_to_pixel(0, 0, 1) == pytest.approx((256, 256))
    x, y = W.lonlat_to_pixel(77.2, 28.6, 19)
    x2, y2 = W.lonlat_to_pixel(77.2, 28.601, 19)
    assert x2 == pytest.approx(x) and y2 < y                           # 北へ行くと y は小さくなる


def test_tiles_for_window():
    assert W.tiles_for_window(300, 300, 40) == [(1, 1)]
    assert W.tiles_for_window(256, 256, 10) == [(0, 0), (1, 0), (0, 1), (1, 1)]


@pytest.mark.parametrize("angle", [0, 30, 90, 135, -60])
def test_scale_bar_is_perpendicular_and_right_length(angle):
    p0, p1 = W.scale_bar(100, 100, angle, 12, 0.25)
    assert math.dist(p0, p1) == pytest.approx(48)
    assert ((p0[0] + p1[0]) / 2, (p0[1] + p1[1]) / 2) == pytest.approx((100, 100))
    # 画像の y は下向きなので、道の向きは (cos, -sin)
    road = (math.cos(math.radians(angle)), -math.sin(math.radians(angle)))
    bar = (p1[0] - p0[0], p1[1] - p0[1])
    assert road[0] * bar[0] + road[1] * bar[1] == pytest.approx(0, abs=1e-9)


def test_scale_bar_east_west_road_gives_vertical_bar():
    p0, p1 = W.scale_bar(0, 0, 0, 10, 1)
    assert p0[0] == pytest.approx(0, abs=1e-9) and p1[0] == pytest.approx(0, abs=1e-9)
    assert abs(p1[1] - p0[1]) == pytest.approx(10)


def test_sample_points_avoids_given_points():
    pieces = pd.DataFrame({"x": np.arange(0, 3000, 10.0), "y": 0.0, "len_m": 10.0, "reason": "a"})
    s = W.sample_points(pieces, {"a": 20}, seed=3, min_gap=300, avoid=[(1500.0, 0.0)])
    assert (np.abs(s.x - 1500) >= 300).all()


def test_road_class():
    assert W.road_class("secondary") == "major"
    assert W.road_class("['trunk', 'trunk_link']") == "major"
    assert W.road_class("tertiary") == "minor"
    assert W.road_class(None) == "minor"


def _judged() -> pd.DataFrame:
    return pd.DataFrame({"reason": ["a"] * 4 + ["b"] * 3,
                         "judgement": ["wide", "narrow", "borderline", "not_visible", "wide", "wide", "narrow"]})


def test_share_table_ignores_not_visible_in_shares():
    t = W.share_table(_judged())
    assert t.loc["a", "visible"] == 3
    assert t.loc["a", "narrow_%"] == pytest.approx(33)
    assert t.loc["b", "wide_%"] == pytest.approx(67)


def test_narrow_km_scales_shares_by_route_length():
    t = W.narrow_km(_judged(), {"a": 30.0, "b": 9.0, "c": 5.0}, n_boot=200)
    assert t.loc["a", "narrow_km"] == pytest.approx(10.0)
    assert t.loc["a", "narrow_or_border_km"] == pytest.approx(20.0)
    assert t.loc["b", "narrow_km"] == pytest.approx(3.0)
    assert t.loc["c", "visible"] == 0                                   # 点の無い組は見積もらない
    assert t.loc["all", "narrow_km"] == pytest.approx(13.0)
    lo, hi = t.attrs["ci90"]["narrow_km"]
    assert lo <= 13.0 <= hi


def test_suspect_km_flags_minor_gps_pwd_and_major_without_buses():
    roads = pd.DataFrame({"highway": ["residential", "secondary", "tertiary", "secondary", "primary"],
                          "bus_gps_vehicles": [20, 50, 0, 0, 0]})
    pieces = pd.DataFrame({"route": ["R"] * 5 + ["S"], "edge": [0, 1, 2, 3, 4, -1], "len_m": 1000.0,
                           "reason": ["bus_gps", "bus_gps", "pwd", "osm_major", "bus_route", "unmatched"]})
    t = W.suspect_km(pieces, roads)
    assert t.loc["R", "gps_minor"] == pytest.approx(1.0)
    assert t.loc["R", "pwd"] == pytest.approx(1.0)
    assert t.loc["R", "major_nobus"] == pytest.approx(1.0)
    assert t.loc["R", "suspect_km"] == pytest.approx(3.0)
    assert t.loc["R", "route_km"] == pytest.approx(5.0)
    assert t.loc["S", "suspect_km"] == pytest.approx(0.0)
