import pandas as pd
import pytest

from tsh import p4_demo as D
from tsh import p4_uncovered as U


def test_heat_grid_sums_people_and_picks_largest_layer():
    x0, y0 = 700_000.0, 3_170_000.0          # デリー付近（UTM 43N）
    cells = pd.DataFrame({
        "layer": [U.LAYERS[0], U.LAYERS[4], U.LAYERS[4], U.LAYERS[1], U.LAYERS[5]],
        "pop": [100.0, 80.0, 50.0, 10.0, 0.0],
        "x": [x0 + 50, x0 + 150, x0 + 250, x0 + 600, x0 + 50],
        "y": [y0 + 50, y0 + 50, y0 + 350, y0 + 50, y0 + 50],
    })
    h = D.heat_grid(cells, size_m=500)
    assert h["size_m"] == 500 and len(h["layers"]) == len(U.LAYERS)
    rows = sorted(h["cells"], key=lambda r: r[1])          # 経度の順 = 西のマスが先
    assert [r[2] for r in rows] == [230, 10]              # 人のいないマスの行（pop 0）は数えない
    assert rows[0][3] == 4 and rows[1][3] == 1            # 130 人の段 ⑤ が 100 人の ① より多い
    assert 28 < rows[0][0] < 29 and 77 < rows[0][1] < 78


def test_heat_grid_rejects_bad_size():
    with pytest.raises(ValueError):
        D.heat_grid(pd.DataFrame(columns=["layer", "pop", "x", "y"]), size_m=0)


def test_battery_profile_picks_lowest_bus_and_draws_charges():
    bus_day = pd.DataFrame({"route": ["R", "R"], "bus": [1, 2], "range_km": [100.0, 100.0],
                            "min_km_left_incl_depot": [60.0, 40.0], "km_left_at_depot_night": [55.0, 35.0],
                            "charges": [1, 2], "km_driven_incl_depot": [100.0, 120.0]})
    events = pd.DataFrame({"route": ["R", "R", "R"], "bus": [1, 2, 2], "start": ["07:00", "07:10", "08:10"],
                           "end": ["07:05", "07:15", "08:15"], "km_before": [80.0, 70.0, 50.0],
                           "km_after": [90.0, 80.0, 60.0]})
    deps = pd.DataFrame({"route": ["R"] * 3, "bus": [1, 2, 2], "depart": ["06:00", "06:10", "09:00"]})
    b = D.battery_profile("R", bus_day, events, deps)
    assert b["bus"] == 2 and b["min_km_left"] == 40.0
    assert b["points"][0] == [370, 100.0]                          # 06:10, leaves the depot full
    assert b["points"][1:5] == [[430, 70.0], [435, 80.0], [490, 50.0], [495, 60.0]]
    assert b["points"][-1] == [570, 35.0]                          # 30 min after the last departure (09:00)
    assert D.battery_profile("other", bus_day, events, deps) is None


def test_to_min():
    assert D.to_min("06:05") == 365 and D.to_min("21:59") == 1319
