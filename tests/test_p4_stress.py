"""tsh.p4_stress のテスト（電費・所要時間を悪くしたときの電池の計算）。"""
from __future__ import annotations

import pytest

from tsh import p4_schedule as S
from tsh import p4_stress as X


def _route(cycle_km=10.0, buses=2, kind="out-and-back", name="A #1", station="A", depot_km=0.0):
    bands = (S.Band("am", 6 * 60, 12 * 60, buses, 40.0), S.Band("pm", 12 * 60, 22 * 60, buses, 40.0))
    return X.RouteInput(name, station, kind, cycle_km, buses, depot_km, bands)


def test_stressed_bands_scale_only_driving_time():
    b = (S.Band("x", 0, 60, 2, 30.0),)
    out = X.stressed_bands(b, "out-and-back", 1.2)          # 折り返し 2 × 5 分は同じ: (30 − 10) × 1.2 + 10
    assert out[0].cycle_min == pytest.approx(34.0)
    assert out[0].buses == 2
    loop = X.stressed_bands(b, "loop", 1.2)                  # 循環は 5 分: (30 − 5) × 1.2 + 5
    assert loop[0].cycle_min == pytest.approx(35.0)
    assert X.stressed_bands(b, "loop", 1.0)[0].cycle_min == pytest.approx(30.0)


def test_higher_consumption_lowers_battery_and_can_break_range():
    r = _route(cycle_km=10.0)
    base = X.simulate_route(r, 1.0, 1.0)
    worse = X.simulate_route(r, 1.3, 1.0)
    assert worse.min_km_left < base.min_km_left
    long = _route(cycle_km=30.0)
    assert X.simulate_route(long, 1.0, 1.0).ok or not X.simulate_route(long, 1.5, 1.0).ok


def test_slow_day_means_fewer_departures():
    r = _route()
    assert len(X.simulate_route(r, 1.0, 1.2).departures) < len(X.simulate_route(r, 1.0, 1.0).departures)


def test_summary_counts_and_units():
    routes = [_route(name="A #1"), _route(name="A #2", cycle_km=12.0)]
    plans = X.network(routes, 1.2, 1.0)
    s = X.summarize(routes, plans, 1.2, 1.0)
    assert s["range_km_at_this_consumption"] == pytest.approx(100 / 1.2, abs=0.05)
    assert s["min_battery_left_km"] == pytest.approx(s["min_battery_left_kwh"] / 1.2, abs=0.1)
    assert s["buses_out_of_range"] == 0 or not s["all_buses_within_range"]
    assert s["chargers_total"] >= 1


def test_max_consumption_is_threshold():
    routes = [_route(cycle_km=10.0)]
    lim = X.max_consumption(routes, 1.0, lo=1.0, hi=2.0, step=0.1)
    assert lim == pytest.approx(1.3)
    assert all(p.ok for p in X.network(routes, lim, 1.0).values())
    assert not all(p.ok for p in X.network(routes, 1.4, 1.0).values())
    # lo で収まらなければ lo − step
    assert X.max_consumption([_route(cycle_km=20.0)], 1.0, lo=1.0, hi=2.0, step=0.1) == pytest.approx(0.9)


def test_faster_charger_restores_battery_and_is_restored_after():
    from tsh import p4_fleet as F
    r = [_route(cycle_km=12.0)]
    slow_ch = X.network(r, 1.3, 1.0)["A #1"].min_km_left
    with X.charger_kw(150.0):
        fast_ch = X.network(r, 1.3, 1.0)["A #1"].min_km_left
        assert X.summarize(r, X.network(r, 1.3, 1.0), 1.3, 1.0)["charger_kw"] == 150.0
    assert fast_ch > slow_ch
    assert S.CHARGER_KW == F.CHARGER_KW
