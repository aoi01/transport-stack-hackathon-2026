"""tsh.p4_stations のテスト（フィーダーを付ける駅の選び方）。"""
from __future__ import annotations

import pandas as pd
import pytest

from tsh import p4_stations as S


def test_bus_departures_near_counts_stops_within_radius():
    stations = pd.DataFrame({"stop_id": [1], "stop_lat": [28.6000], "stop_lon": [77.2000]})
    # 300 m 北のバス停（便 10）と、900 m 北のバス停（便 50）
    stops = pd.DataFrame({"stop_id": ["a", "b"], "stop_lat": [28.6000 + 300 / 110540, 28.6000 + 900 / 110540],
                          "stop_lon": [77.2, 77.2], "departures": [10, 50]})
    out = S.bus_departures_near(stations, stops, radius_m=500)
    assert out.loc[1, "bus_stops"] == 1 and out.loc[1, "bus_departures"] == 10


def test_rank_prefers_high_demand_and_low_bus_supply():
    df = pd.DataFrame({"stop_id": [1, 2, 3, 4], "demand": [60_000, 60_000, 5_000, 80_000],
                       "bus_departures": [100, 2_000, 0, 400]})
    r = S.rank(df, min_demand=10_000)
    # 3 は需要が少ないので外す。1（6 万人 / 101 便）> 4（8 万人 / 401 便）> 2（6 万人 / 2001 便）
    assert r.stop_id.tolist() == [1, 4, 2]
    assert r.gap.iloc[0] == pytest.approx(60_000 / 101)


def test_select_by_fleet():
    r = pd.DataFrame({"stop_id": [1, 2, 3, 4, 5], "gap": [9, 8, 7, 6, 5]})
    assert S.select(r, fleet=500, buses_per_station=200).stop_id.tolist() == [1, 2]
    with pytest.raises(ValueError):
        S.select(r, fleet=500, buses_per_station=0)


def test_in_area_filters_by_polygon():
    from shapely.geometry import box
    stations = pd.DataFrame({"stop_id": [1, 2], "stop_lat": [28.60, 28.40], "stop_lon": [77.20, 77.05]})
    area = box(77.0, 28.5, 77.4, 28.9)          # デリー市の代わりの四角
    assert S.in_area(stations, area).tolist() == [True, False]
