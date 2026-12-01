"""tsh.p4_schedule のテスト（時間帯ごとの台数、発車時刻、1 台ずつの電池の計算、充電器の数）。"""
from __future__ import annotations


from tsh import p4_schedule as S


def test_band_buses_square_root_over_time():
    # 需要が半分・1 周の時間が同じ → √0.5 ≈ 0.707 倍
    assert S.band_buses(n_peak=10, d_peak=100, c_peak=60, d_band=50, c_band=60) == 7
    # 需要がほぼ無くても、20 分間隔は守る（1 周 60 分 → 3 台）
    assert S.band_buses(n_peak=10, d_peak=100, c_peak=60, d_band=0.01, c_band=60) == 3
    # 需要が多くても、ピークの台数（路線のバスの数）を超えない
    assert S.band_buses(n_peak=10, d_peak=100, c_peak=60, d_band=900, c_band=60) == 10


def _bands(n_mid: int):
    # 6〜11 時 4 台、11〜16 時 n_mid 台、16〜22 時 4 台。1 周 40 分
    return [S.Band("am", 6 * 60, 11 * 60, 4, 40.0), S.Band("midday", 11 * 60, 16 * 60, n_mid, 40.0),
            S.Band("pm", 16 * 60, 22 * 60, 4, 40.0)]


def test_departures_are_evenly_spaced_in_each_band():
    plan = S.schedule_route(cycle_km=6.0, bands=_bands(2), buses=4, station_charge_min=5)
    am = [d for d in plan.departures if 6 * 60 <= d[1] < 11 * 60]
    gaps = {round(b[1] - a[1], 6) for a, b in zip(am[:-1], am[1:], strict=True)}
    assert gaps == {10.0}                                  # 40 分 ÷ 4 台
    mid = [d for d in plan.departures if 11 * 60 <= d[1] < 16 * 60]
    assert {round(b[1] - a[1], 6) for a, b in zip(mid[:-1], mid[1:], strict=True)} == {20.0}


def test_short_route_stays_in_range_with_layover_charging():
    plan = S.schedule_route(cycle_km=6.0, bands=_bands(2), buses=4, station_charge_min=5)
    assert plan.ok and plan.min_km_left >= 0
    assert plan.chargers >= 1


def test_long_route_needs_idle_charging_and_reduces_midday_service():
    # 1 周 14 km・40 分、折り返しの充電なし → 1 日走ると 160 km を超える。昼の台数を減らして休ませて充電する
    bands = [S.Band("am", 6 * 60, 11 * 60, 4, 40.0), S.Band("midday", 11 * 60, 16 * 60, 4, 40.0),
             S.Band("pm", 16 * 60, 22 * 60, 4, 40.0)]
    plan = S.schedule_route(cycle_km=14.0, bands=bands, buses=4, station_charge_min=0, max_headway=20)
    assert plan.ok and plan.min_km_left >= 0
    assert plan.bands[1].buses < 4                        # 昼を減らした
    assert plan.bands[1].buses >= 2                       # 20 分間隔（40 / 20 = 2 台）は守る


def test_infeasible_when_range_cannot_be_kept():
    bands = [S.Band("all", 6 * 60, 22 * 60, 2, 40.0)]
    plan = S.schedule_route(cycle_km=40.0, bands=bands, buses=2, station_charge_min=0, max_headway=20)
    assert not plan.ok


def test_idle_buses_share_chargers_by_charging_minutes():
    # 10 台のうち昼は 2 台だけ走り、8 台が休む。休むバスは満充電に近いので、充電器は 8 基も要らない
    bands = [S.Band("am", 6 * 60, 11 * 60, 10, 60.0), S.Band("midday", 11 * 60, 16 * 60, 3, 60.0),
             S.Band("pm", 16 * 60, 22 * 60, 10, 60.0)]
    plan = S.schedule_route(cycle_km=6.0, bands=bands, buses=10, station_charge_min=5)
    assert plan.ok
    assert plan.chargers <= 4


def test_no_service_gap_between_periods():
    # 1 周 48 分。前は時間帯の終わりまでに 1 周できない便を出さず、7:12〜8:00 に空白ができていた
    bands = [S.Band("early", 6 * 60, 8 * 60, 4, 48.0), S.Band("am", 8 * 60, 11 * 60, 6, 48.0),
             S.Band("midday", 11 * 60, 16 * 60, 3, 48.0)]
    plan = S.schedule_route(cycle_km=10.0, bands=bands, buses=6, station_charge_min=5)
    times = sorted(t for _, t in plan.departures)
    gaps = [b - a for a, b in zip(times[:-1], times[1:], strict=True)]
    assert max(gaps) <= 20 * 1.5
    assert times[0] == 6 * 60 and times[-1] < 16 * 60
    # 同じバスが、前の便を走り終える前に次の便を出さない
    by_bus = {}
    for bus, t in plan.departures:
        by_bus.setdefault(bus, []).append(t)
    for ts in by_bus.values():
        ts.sort()
        assert all(b - a >= 48.0 - 1e-9 for a, b in zip(ts[:-1], ts[1:], strict=True))


def test_switch_from_busy_peak_keeps_short_gap():
    # 夕方は 6 台で 1 周 79 分（間隔 13 分）、20 時から 4 台で 1 周 62 分。20 時には全部が走っている
    bands = [S.Band("pm", 16 * 60, 20 * 60, 6, 79.0), S.Band("evening", 20 * 60, 22 * 60, 4, 62.0)]
    plan = S.schedule_route(cycle_km=10.0, bands=bands, buses=6, station_charge_min=5)
    times = sorted(t for _, t in plan.departures)
    gaps = [b - a for a, b in zip(times[:-1], times[1:], strict=True)]
    assert max(gaps) <= 20.0
