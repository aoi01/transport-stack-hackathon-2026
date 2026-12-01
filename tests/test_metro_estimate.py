"""tsh.metro_estimate のテスト（乗降数 → 時間帯ごとの駅 × 駅 → 区間の人数）。"""
from __future__ import annotations

from datetime import date

import numpy as np
import pandas as pd
import pytest

from tsh import metro as M
from tsh import metro_estimate as E
from test_metro import _gtfs


def _footfall() -> pd.DataFrame:
    # 平日 2 日（10/1 火、10/2 水）と土曜 1 日。駅 1 は 8 時に入場 100・110、駅 5 は 8 時に出場 90・110
    rows = []
    for d, ent, ext in ((date(2024, 10, 1), 100, 90), (date(2024, 10, 2), 110, 110), (date(2024, 10, 5), 999, 999)):
        rows.append((d, 1, "entry", 8, ent))
        rows.append((d, 5, "exit", 8, ext))
    return pd.DataFrame(rows, columns=["date", "stop_id", "kind", "hour", "count"])


def test_weekday_margins_average_weekdays_only():
    ent, ext = E.weekday_margins(_footfall(), stations=[1, 2, 3, 4, 5], holidays=set())
    assert ent.loc[8, 1] == pytest.approx(105.0)
    assert ext.loc[8, 5] == pytest.approx(100.0)
    assert ent.loc[8, 5] == 0.0


def test_weekday_margins_skip_holidays():
    ent, _ = E.weekday_margins(_footfall(), stations=[1, 5], holidays={date(2024, 10, 2)})
    assert ent.loc[8, 1] == pytest.approx(100.0)


def test_seed_matrix_maps_codes_and_adds_floor():
    od = pd.DataFrame({"o": [1, 1, 3], "d": [5, 5, 1], "trips": [10.0, 5.0, 4.0]})
    seed = E.seed_matrix(od, stations=[1, 3, 5], floor_share=0.0)
    assert seed[0, 2] == 15.0 and seed[1, 0] == 4.0 and seed[2, 2] == 0.0
    floored = E.seed_matrix(od, stations=[1, 3, 5], floor_share=0.01)
    assert (floored[~np.eye(3, dtype=bool)] > 0).all()       # 種に無い組にも少し流れる
    assert np.diag(floored).sum() == 0.0                      # 同じ駅どうしは 0
    assert floored.sum() == pytest.approx(19.0 * 1.01)


def test_estimate_hour_matches_margins_and_assigns():
    net = M.Network.from_gtfs(_gtfs(), service="weekday")
    st = net.stations
    seed = np.ones((len(st), len(st))) - np.eye(len(st))
    ent = pd.Series(0.0, index=st)
    ext = pd.Series(0.0, index=st)
    ent[1], ext[5] = 120.0, 120.0
    seg, od = E.estimate_hour(net, seed, ent, ext)
    assert od.sum(axis=1)[st.index(1)] == pytest.approx(120.0)
    load = seg.set_index(["line", "from_stop", "to_stop"]).load
    assert load[("RED", 1, 2)] == pytest.approx(120.0)
    assert load[("BLUE", 4, 5)] == pytest.approx(120.0)


def test_direction_flip_detects_reversal():
    seg = pd.DataFrame({
        "line": ["BLUE"] * 4, "from_stop": [1, 2, 1, 2], "to_stop": [2, 1, 2, 1], "hour": [9, 9, 18, 18],
        "load": [100.0, 40.0, 30.0, 90.0],
    })
    r = E.direction_flip(seg, line="BLUE", a=1, b=2, am=(9,), pm=(18,))
    assert r == {"am_a_to_b": 100.0, "am_b_to_a": 40.0, "pm_a_to_b": 30.0, "pm_b_to_a": 90.0, "flips": True}
