"""tsh.p4_shape: 路線の線を道の形に沿わせる（描き方だけ）。"""
from tsh import p4_shape as S

A, B, D = [77.1, 28.6], [77.102, 28.6], [77.102, 28.602]
BEND = [77.101, 28.6005]          # A と B の間で道が曲がる点


def test_straight_segment_follows_road_shape_both_ways():
    idx = S.edge_index([([A, BEND, B], 230.0)])
    out, hit, n = S.shape_line([A, B, A], idx)        # 往復（行きと帰りで同じ道）
    assert out == [A, BEND, B, BEND, A]
    assert (hit, n) == (2, 2)


def test_shorter_of_parallel_roads_is_used():
    far = [77.101, 28.603]
    idx = S.edge_index([([A, far, B], 900.0), ([A, BEND, B], 230.0)])
    out, _, _ = S.shape_line([A, B], idx)
    assert out == [A, BEND, B]


def test_unknown_segment_stays_straight_and_ends_are_kept():
    idx = S.edge_index([([A, BEND, B], 230.0)])
    out, hit, n = S.shape_line([A, B, D], idx)
    assert out == [A, BEND, B, D]
    assert (hit, n) == (1, 2)


def test_rounding_off_by_one_in_last_digit_still_matches():
    idx = S.edge_index([([[77.1000004, 28.6], BEND, B], 230.0)])   # 丸めで 77.100000 / 77.100001 の境
    out, hit, _ = S.shape_line([[77.100001, 28.6], B], idx)
    assert hit == 1 and out[1] == BEND


def test_shape_routes_reports_share_and_keeps_properties():
    f = {"type": "Feature", "properties": {"route": "X #1", "cycle_km": 0.46},
         "geometry": {"type": "LineString", "coordinates": [A, B, A]}}
    stats = S.shape_routes([f], S.edge_index([([A, BEND, B], 230.0)]))
    assert stats["share_on_road_shape"] == 1.0
    assert f["properties"] == {"route": "X #1", "cycle_km": 0.46}
    assert f["geometry"]["coordinates"][1] == BEND
