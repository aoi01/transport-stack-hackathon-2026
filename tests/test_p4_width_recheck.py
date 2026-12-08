import numpy as np
import pandas as pd
import pytest

from tsh import p4_width_recheck as W


def _route(name, coords, new_people=100, buses=2):
    return {"type": "Feature", "geometry": {"type": "LineString", "coordinates": coords},
            "properties": {"route": name, "station": "S", "new_people": new_people, "buses_peak": buses,
                           "length_km": 1.0}}


def test_point_line_distance_perpendicular_and_endpoint():
    line = np.array([[0.0, 0.0], [100.0, 0.0]])
    pts = np.array([[50.0, 10.0], [130.0, 0.0], [-3.0, 4.0]])
    assert W.point_line_distance(pts, line) == pytest.approx([10.0, 30.0, 5.0])


def test_point_line_distance_needs_two_points():
    with pytest.raises(ValueError):
        W.point_line_distance(np.zeros((1, 2)), np.zeros((1, 2)))


def test_recheck_flags_only_routes_through_narrow_points():
    lat = 28.6
    dlat = 5 / W.M_PER_DEG_LAT        # 5 m north of the road
    routes = {"features": [
        _route("A", [[77.0, lat], [77.01, lat]], new_people=300, buses=3),
        _route("B", [[77.2, lat], [77.21, lat]], new_people=700, buses=2),
    ]}
    points = pd.DataFrame({
        "id": ["p1", "p2", "p3"],
        "lat": [lat + dlat, lat + dlat, lat + 0.01],          # p3 is ~1 km away from both
        "lon": [77.005, 77.205, 77.005],
        "reason": ["bus_gps", "pwd", "bus_gps"],
        "judgement": ["narrow", "wide", "narrow"],
    })
    pts, per, s = W.recheck(routes, points)
    assert pts.id.tolist() == ["p1", "p2"]
    assert pts.production_routes.tolist() == ["A", "B"]
    per = per.set_index("route")
    assert per.loc["A", "width_status"] == "narrow spot found"
    assert per.loc["A", "narrow_point_ids"] == "p1"
    assert per.loc["B", "width_status"] == "checked points wide"
    assert s["routes_with_narrow_spot"] == 1
    assert s["people_newly_served_on_flagged_routes"] == 300
    assert s["people_newly_served_on_flagged_routes_%"] == 30.0
    assert s["buses_on_flagged_routes"] == 3


def test_recheck_rejects_non_linestring():
    routes = {"features": [{"type": "Feature", "geometry": {"type": "Point", "coordinates": [77, 28]},
                            "properties": {"route": "X"}}]}
    with pytest.raises(ValueError):
        W.recheck(routes, pd.DataFrame({"id": [], "lat": [], "lon": [], "reason": [], "judgement": []}))
