"""tsh.crowding の便数（車内人数の分母）の選び方。"""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from tsh import crowding as K


def _agg() -> pd.DataFrame:
    # 1: GPS の路線で、区間を通った便が数えられている
    # 2: GPS の路線だが、その区間・時間帯の通過が無い（始発の時刻で数えた便数に戻る）
    # 3: 時刻表で代用する路線（GPS の捕捉が低い）
    return pd.DataFrame({
        "trips": [2.0, 4.0, np.nan], "seg_trips": [9.0, np.nan, 5.0], "sched_trips": [1.0, 1.0, 3.0],
        "ndays": [5, 5, 5], "use_sched": [False, False, True],
    })


def test_start_mode_keeps_phase1_behaviour():
    total, src = K.choose_trips(_agg(), mode="start")
    np.testing.assert_allclose(total, [2.0, 4.0, 15.0])
    assert list(src) == ["GPS", "GPS", "時刻表"]


def test_segment_mode_uses_passages_through_the_segment():
    total, src = K.choose_trips(_agg(), mode="segment")
    np.testing.assert_allclose(total, [9.0, 4.0, 15.0])
    assert list(src) == ["GPS区間", "GPS", "時刻表"]


def test_normalize_keeps_route_total_and_segment_timing():
    # 路線の便は始発で 7 時に 4 本、8 時に 6 本（計 10）。区間 3 では通過が 8 時 3 本・9 時 5 本（計 8、取りこぼしあり）
    route_hour = pd.DataFrame({"route_id": ["r", "r"], "day_type": ["weekday"] * 2, "hr": [7, 8], "trips": [4.0, 6.0]})
    seg = pd.DataFrame({"route_id": ["r", "r"], "seq": [3, 3], "day_type": ["weekday"] * 2, "hr": [8, 9],
                        "seg_trips": [3.0, 5.0]})
    out = K.normalize_segment_trips(seg, route_hour).set_index("hr").seg_trips
    assert out.sum() == pytest.approx(10.0)          # 合計は始発で数えた便数
    assert out[8] == pytest.approx(3.75) and out[9] == pytest.approx(6.25)   # 配分は区間の通過


def test_normalize_without_route_count_gives_nan():
    route_hour = pd.DataFrame({"route_id": ["other"], "day_type": ["weekday"], "hr": [7], "trips": [4.0]})
    seg = pd.DataFrame({"route_id": ["r"], "seq": [0], "day_type": ["weekday"], "hr": [8], "seg_trips": [3.0]})
    assert K.normalize_segment_trips(seg, route_hour).seg_trips.isna().all()


def test_trips_mode_from_environment(monkeypatch):
    monkeypatch.setenv("TSH_TRIPS_BY", "segment")
    assert K.trips_mode() == "segment"
    monkeypatch.setenv("TSH_TRIPS_BY", "nonsense")
    try:
        K.trips_mode()
    except ValueError:
        pass
    else:
        raise AssertionError("不正な値は ValueError")
