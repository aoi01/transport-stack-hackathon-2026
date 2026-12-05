"""tsh.p4_plan のテスト（データを使わない部分）。"""
from __future__ import annotations

import pandas as pd
import pytest

from tsh import p4_plan as P


class _Ctx:
    stations = pd.DataFrame({"stop_name": ["A", "B", "C"], "gap": [1.0, 3.0, 2.0], "demand": [30.0, 10.0, 20.0]})


def test_candidate_stations_by_rule_and_by_name():
    assert P.candidate_stations(_Ctx(), P.Strategy()).stop_name.tolist() == ["B", "C", "A"]
    by_demand = P.candidate_stations(_Ctx(), P.Strategy(station_rule="demand", n_stations=2))
    assert by_demand.stop_name.tolist() == ["A", "C"]
    assert P.candidate_stations(_Ctx(), P.Strategy(stations=("C",))).stop_name.tolist() == ["C"]
    with pytest.raises(ValueError, match="Z"):
        P.candidate_stations(_Ctx(), P.Strategy(stations=("Z",)))


def test_cycle_minutes_out_and_back_vs_loop():
    assert P.cycle_minutes("out-and-back", 6.0, 12.0) == (2 * (30 + P.LAYOVER_MIN), 12.0)
    assert P.cycle_minutes("loop", 6.0, 12.0) == (30 + P.LAYOVER_MIN, 6.0)


def test_select_ilp_beats_ratio_greedy_and_splits_gain():
    import numpy as np
    # 人口のマス 0..5。A は 1 台で 3 人、B・C は 2 台でそれぞれ 4 人（重ならない）。予算 4 台なら B + C（8 人）が最適
    w = np.array([1.0, 1.0, 1.0, 2.0, 2.0, 4.0])
    cands = [("A", 1, np.array([0, 1, 2]), 0), ("B", 2, np.array([3, 4]), 1), ("C", 2, np.array([5]), 2)]
    gain = P._select_ilp(cands, w, budget=4)
    assert set(gain) == {"B", "C"} and sum(gain.values()) == 8.0
