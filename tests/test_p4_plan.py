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


def test_cycle_minutes_with_different_return_path():
    assert P.cycle_minutes("out-and-back", 6.0, 12.0, back_km=4.0) == (50 + 2 * P.LAYOVER_MIN, 10.0)


def test_charger_allowance_fits_station_cap():
    a = P.charger_allowance({"r1": 3, "r2": 2, "r3": 1}, cap=4)
    assert sum(a.values()) <= 4 and min(a.values()) >= 1
    assert a["r3"] == 1
    assert P.charger_allowance({"r1": 1, "r2": 2}, cap=4) == {"r1": 1, "r2": 2}


def test_station_chargers_sums_routes_per_band():
    from tsh import p4_schedule as S
    mk = lambda by: S.RoutePlan(True, (), (), 0.0, (), max(by), tuple(by))   # noqa: E731
    # 路線ごとの最大の和は 3 + 3 = 6 だが、時間帯ごとの和の最大は 4
    assert P.station_chargers([mk([3, 1, 1]), mk([1, 1, 3])]) == 4


def test_outside_delhi_counts_as_served():
    from shapely.geometry import box
    pop = pd.DataFrame({"x": [0.5, 2.0], "y": [0.5, 2.0], "pop": [10.0, 20.0], "served": [False, False]})
    out = P.outside_as_served(pop, box(0, 0, 1, 1))
    assert out.served.tolist() == [False, True] and out.in_delhi.tolist() == [True, False]


def _two_way_street():
    """0 - 1 - 2 の一直線（各 1 km、両方向）。行きの向きは既存の系統 102A の下り（route_id 1）、
    帰りの向きは上り（route_id 4）が走る。"""
    import networkx as nx
    from types import SimpleNamespace
    g = nx.DiGraph()
    for a in range(2):
        g.add_edge(a, a + 1, length=1000.0, bus=True, routes={"1"})
        g.add_edge(a + 1, a, length=1000.0, bus=True, routes={"4"})
    xy = {0: (0.0, 0.0), 1: (1000.0, 0.0), 2: (2000.0, 0.0)}
    lp = pd.DataFrame({"x": [500.0], "y": [100.0], "pop": [10.0], "served": [False]})
    return SimpleNamespace(g=g, xy=xy), lp


def test_copy_rule_can_merge_up_and_down_directions(monkeypatch):
    monkeypatch.setattr(P, "line_of", lambda: {"1": "102A", "4": "102A"})
    ctx, lp = _two_way_street()
    info = P._route_info(ctx, [0, 1, 2], "out-and-back", lp, back=[2, 1, 0])
    # 上り・下りを別に数えると、どの 1 路線とも半分（≤ 70%）なので残る。まとめると 100% で外れる
    assert info is not None
    assert info["copy"] == pytest.approx(0.5)
    assert info["copy_line"] == pytest.approx(1.0)
    assert P._route_info(ctx, [0, 1, 2], "out-and-back", lp, back=[2, 1, 0], merge_directions=True) is None


def test_copy_rule_merges_directions_by_default_and_old_rule_is_compared():
    from tsh import p4_compare
    assert P.Strategy().copy_merge_directions is True
    old = [s for s in p4_compare.VARIANTS if s.name == "copy_per_direction"]
    assert len(old) == 1 and old[0].copy_merge_directions is False


def test_band_recovery_is_max_buffer_in_band_and_zero_without_column():
    from types import SimpleNamespace
    x = pd.DataFrame({"hour": [6, 7, 8, 9], "buffer_min": [1.0, 3.0, 9.0, 2.0]})
    b = SimpleNamespace(start_min=6 * 60, end_min=8 * 60)
    assert P.band_recovery(x, b) == 3.0                     # 8 時は時間帯の外
    assert P.band_recovery(x.drop(columns="buffer_min"), b) == 0.0


def test_strategy_trip_time_defaults():
    s = P.Strategy()
    assert s.route_speed and s.speed_direction and s.speed_p85 == "buffer"


def test_peak_concurrent_counts_overlapping_charges():
    from tsh import p4_schedule as S

    def mk(spans):
        ev = tuple(S.ChargeEvent(0, a, b, 0.0, 0.0, 0.0, "layover") for a, b in spans)
        return S.RoutePlan(True, (), (), 0.0, (), 1, (1,), charge_events=ev)
    # 0〜5 と 3〜8 は重なる（2 台）。5〜10 は 0〜5 の終わりと同じ時刻に始まるので重ならない
    assert P.peak_concurrent([mk([(0, 5), (5, 10)]), mk([(3, 8)])]) == 2
    assert P.peak_concurrent([mk([(0, 5)]), mk([(5, 10)])]) == 1
    assert P.peak_concurrent([]) == 0


def test_share_station_staggers_routes():
    # 同じ 1 周 30 分・1 台の路線 3 本。ずらさなければ折り返しの充電（5 分）が 3 本とも重なる → ずらして 1 基に
    from tsh import p4_schedule as S
    bands = [S.Band("am", 6 * 60, 8 * 60, 1, 30.0)]
    inputs = {n: (6.0, bands, 1, [1.0], 0.0) for n in ("a", "b", "c")}
    out = {n: P._schedule_one(inputs[n]) for n in inputs}
    assert P.peak_concurrent(list(out.values())) == 3
    k = P._share_station(list(inputs), inputs, out, 1)
    assert k == 1 and P.peak_concurrent(list(out.values())) == 1
    assert len({p.offset_min for p in out.values()}) == 3          # 発車をずらして、どの路線も充電できる
    assert all(len(p.charge_events) == 4 and p.ok for p in out.values())


def test_oneway_6m_is_default_and_previous_roads_are_compared():
    from tsh import p4_compare
    assert P.Strategy().oneway_6m is True
    old = [s for s in p4_compare.VARIANTS if s.name == "no_oneway_6m"]
    assert len(old) == 1 and old[0].oneway_6m is False
    others = [s for s in p4_compare.VARIANTS if s.name != "no_oneway_6m"]
    assert all(s.oneway_6m for s in others)


def test_build_refuses_strategy_with_other_road_network():
    from types import SimpleNamespace
    ctx = SimpleNamespace(oneway_6m=True)
    with pytest.raises(ValueError, match="oneway_6m"):
        P.build(ctx, P.Strategy(oneway_6m=False))
