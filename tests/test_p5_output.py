"""tsh.p5_output のテスト（問題5の成果物の表: 区間 × 向き × 時間帯の車内人数）。"""
from __future__ import annotations

import pandas as pd
import pytest

from tsh import p5_output as P


def test_split_route_direction():
    assert P.split_direction("102ADOWN") == ("102A", "DOWN")
    assert P.split_direction("8UP") == ("8", "UP")
    assert P.split_direction("Special 1") == ("Special 1", "")


def _cells() -> pd.DataFrame:
    return pd.DataFrame({
        "route_id": ["1", "1", "1"], "seq": [0, 1, 0], "day_type": ["weekday", "weekday", "weekend"],
        "hr": [8, 8, 8], "sample_per_trip": [1.0, 2.0, 0.5], "trips_total": [10.0, 10.0, 4.0],
        "n_tickets": [40, 12, 3], "confidence": ["高", "中", "低"],
    })


def _pattern() -> pd.DataFrame:
    return pd.DataFrame({
        "route_id": ["1", "1", "1"], "seq": [0, 1, 2], "stop_id": ["a", "b", "c"],
        "stop_name": ["A", "B", "C"], "stop_lat": [28.6, 28.61, 28.62], "stop_lon": [77.2, 77.21, 77.22],
        "route_short_name": ["8UP"] * 3,
    })


def test_bus_segments_schema_and_values():
    out = P.bus_segments(_cells(), _pattern(), factors={"low": 25.0, "central": 30.0, "high": 50.0},
                         days_per_type={"weekday": 5, "weekend": 2})
    assert list(out.columns) == P.COLUMNS
    row = out[(out.from_stop == "A") & (out.day_type == "weekday")].iloc[0]
    assert row["mode"] == "bus" and row["line"] == "8" and row["direction"] == "UP"
    assert row["to_stop"] == "B"
    assert row["load_per_vehicle"] == pytest.approx(30.0)
    assert row["load_low"] == pytest.approx(25.0) and row["load_high"] == pytest.approx(50.0)
    assert row["vehicles_per_hour"] == pytest.approx(2.0)   # 10 便 / 平日 5 日
    assert row["fullness"] == pytest.approx(30.0 / P.BUS_CAPACITY)
    assert row["level"] == "seats"
    second = out[(out.from_stop == "B") & (out.day_type == "weekday")].iloc[0]
    assert second["level"] == "standing"                     # 60 人 / 定員 70


def test_bus_segments_caps_at_crush_and_flags():
    cells = _cells().assign(sample_per_trip=[5.0, 2.0, 0.5])   # 5 × 30 = 150 人 > 上限
    out = P.bus_segments(cells, _pattern(), factors={"low": 25.0, "central": 30.0, "high": 50.0},
                         days_per_type={"weekday": 5, "weekend": 2})
    row = out[(out.from_stop == "A") & (out.day_type == "weekday")].iloc[0]
    assert row["capped"]
    assert row["load_per_vehicle"] == pytest.approx(P.BUS_CRUSH)
    assert row["load_high"] == pytest.approx(P.BUS_CRUSH)
    assert not out[(out.from_stop == "B")].iloc[0]["capped"]


def test_top_segments_skips_rare_service():
    df = pd.DataFrame({
        "mode": ["bus"] * 2, "line": ["8", "9"], "direction": ["UP"] * 2, "route_id": ["1", "2"],
        "from_stop": ["A", "X"], "to_stop": ["B", "Y"], "day_type": ["weekday"] * 2, "hour": [8, 8],
        "fullness": [1.4, 0.9], "confidence": ["高", "高"], "vehicles_per_hour": [1.0, 4.0], "n_obs": [9.0, 9.0],
    })
    assert P.top_segments(df, n=5).line.tolist() == ["9"]


def test_bus_segments_accepts_cells_with_stop_columns():
    cells = _cells().assign(stop_id="zzz", stop_name="old")   # tsh.crowding の出力にはこの列がある
    out = P.bus_segments(cells, _pattern(), factors={"low": 25.0, "central": 30.0, "high": 50.0},
                         days_per_type={"weekday": 5, "weekend": 2})
    assert set(out.from_stop) == {"A", "B"}


def test_bus_segments_rejects_unordered_factors():
    with pytest.raises(ValueError):
        P.bus_segments(_cells(), _pattern(), factors={"low": 50.0, "central": 30.0, "high": 25.0},
                       days_per_type={"weekday": 5, "weekend": 2})


def test_metro_segments_same_schema():
    seg = pd.DataFrame({
        "line": ["BLUE"], "from_stop": [50], "to_stop": [93], "hour": [8], "load": [12000.0],
        "trains": [20], "load_per_train": [600.0], "capacity": [2400.0], "fullness": [0.25], "level": ["seats"],
    })
    names = {50: "Rajiv Chowk", 93: "Barakhamba"}
    out = P.metro_segments(seg, names, day_type="weekday")
    assert list(out.columns) == P.COLUMNS
    r = out.iloc[0]
    assert r["mode"] == "metro" and r["from_stop"] == "Rajiv Chowk" and r["vehicles_per_hour"] == 20
    assert r["load_per_vehicle"] == pytest.approx(600.0)


def test_top_segments_picks_worst_per_line():
    df = pd.DataFrame({
        "mode": ["bus"] * 3, "line": ["8", "8", "9"], "direction": ["UP"] * 3, "route_id": ["1", "1", "2"],
        "from_stop": ["A", "B", "X"], "to_stop": ["B", "C", "Y"], "day_type": ["weekday"] * 3, "hour": [8, 8, 8],
        "fullness": [0.5, 1.2, 0.9], "confidence": ["高", "高", "高"], "vehicles_per_hour": [4.0, 4.0, 4.0],
        "n_obs": [10.0, 10.0, 10.0],
    })
    top = P.top_segments(df, n=5)
    assert top.line.tolist() == ["8", "9"]
    assert top.iloc[0].from_stop == "B"


def test_to_geojson_lines_with_properties():
    df = pd.DataFrame({
        "mode": ["bus"], "line": ["8"], "direction": ["UP"], "route_id": ["1"],
        "from_stop_id": ["a"], "from_stop": ["A"], "to_stop_id": ["b"], "to_stop": ["B"],
        "day_type": ["weekday"], "hour": [8], "vehicles_per_hour": [4.0], "load_per_vehicle": [42.0],
        "load_low": [36.0], "load_high": [68.0], "capacity": [70.0], "fullness": [0.6], "level": ["standing"],
        "capped": [False], "n_obs": [30.0], "confidence": ["高"],
    })
    coords = {"a": (28.6, 77.2), "b": (28.61, 77.21)}
    gj = P.to_geojson(df, coords)
    assert gj["type"] == "FeatureCollection" and len(gj["features"]) == 1
    f = gj["features"][0]
    assert f["geometry"] == {"type": "LineString", "coordinates": [[77.2, 28.6], [77.21, 28.61]]}
    assert f["properties"]["level"] == "standing" and f["properties"]["load_per_vehicle"] == 42.0


def test_to_geojson_skips_missing_coordinates():
    df = pd.DataFrame({"from_stop_id": ["a"], "to_stop_id": ["zz"], "fullness": [0.1]})
    assert P.to_geojson(df, {"a": (28.6, 77.2)})["features"] == []
