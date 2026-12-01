"""tsh.p4_speed のテスト（駅の周りの、時間帯ごとのバスの速度）。"""
from __future__ import annotations

import pandas as pd
import pytest

from tsh import p4_speed as V


def _links() -> pd.DataFrame:
    # 駅の近く（中点が駅から 1 km）の区間 2 本と、遠く（10 km）の区間 1 本。8 時と 12 時
    rows = []
    for hr, s_near, s_far in ((8, 5.0, 10.0), (12, 7.0, 10.0)):
        rows.append({"hr": hr, "lat": 28.6 + 1000 / 110540, "lon": 77.2, "link_m": 500.0, "sec": 500 / s_near})
        rows.append({"hr": hr, "lat": 28.6 - 1000 / 110540, "lon": 77.2, "link_m": 1500.0,
                     "sec": 1500 / (s_near + 1)})
        rows.append({"hr": hr, "lat": 28.6 + 10_000 / 110540, "lon": 77.2, "link_m": 800.0, "sec": 800 / s_far})
    return pd.DataFrame(rows)


def test_local_speed_uses_only_links_near_station():
    sp = V.local_speed(_links(), lat=28.6, lon=77.2, radius_m=3500)
    # 8 時: 距離で重みをつけた速度 = (500 + 1500) / (500/5 + 1500/6) = 2000 / 350
    assert sp[8] == pytest.approx(2000 / 350 * 3.6)
    assert sp[12] == pytest.approx(2000 / (500 / 7 + 1500 / 8) * 3.6)
    assert sp[12] > sp[8]


def test_local_speed_falls_back_to_city_when_too_few_links():
    sp = V.local_speed(_links(), lat=29.5, lon=77.2, radius_m=3500, min_links=1,
                       fallback=pd.Series({8: 15.0, 12: 20.0}))
    assert sp[8] == 15.0 and sp[12] == 20.0


def test_trip_minutes_adds_layover():
    m = V.trip_minutes(length_km=6.0, speed_kmh=pd.Series({8: 12.0, 12: 18.0}), layover_min=5)
    assert m[8] == pytest.approx(6 / 12 * 60 + 5)
    assert m[12] == pytest.approx(6 / 18 * 60 + 5)
    with pytest.raises(ValueError):
        V.trip_minutes(length_km=8.0, speed_kmh=pd.Series({8: 12.0}))     # 7 km を超える路線は不可
