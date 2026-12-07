"""tsh.p4_schedule のテスト（時間帯ごとの台数、発車時刻、1 台ずつの電池の計算、充電器の数）。"""
from __future__ import annotations


from tsh import p4_schedule as S


def test_band_buses_square_root_over_time():
    # 需要が半分・1 周の時間が同じ → √0.5 ≈ 0.707 倍
    assert S.band_buses(n_peak=10, d_peak=100, c_peak=60, d_band=50, c_band=60) == 7
    # 需要がほぼ無くても、30 分間隔（F.MAX_HEADWAY）は守る（1 周 60 分 → 2 台）
    assert S.band_buses(n_peak=10, d_peak=100, c_peak=60, d_band=0.01, c_band=60) == 2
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
    plan = S.schedule_route(cycle_km=14.0, bands=bands, buses=4, station_charge_min=0, max_headway=20, range_km=160)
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


def test_charge_events_and_battery_levels_on_tiny_route():
    # 1 台・6〜7 時・1 周 30 分 6 km。折り返しで 5 分充電（120 kW → 1 分 2 km 分）。車庫との回送は 1 日 10 km
    bands = [S.Band("am", 6 * 60, 7 * 60, 1, 30.0)]
    plan = S.schedule_route(cycle_km=6.0, bands=bands, buses=1, station_charge_min=5, range_km=160, depot_km=10)
    assert [t for _, t in plan.departures] == [360.0, 390.0]
    ev = plan.charge_events
    assert [(e.start_min, e.end_min, e.kind) for e in ev] == [(385.0, 390.0, "layover"), (415.0, 420.0, "layover")]
    # 朝 155（160 − 回送 5）→ 1 周で 149 → 充電 +10 で 159 → 1 周で 153 → +7 で満充電 160
    assert [(e.km_before, e.km_after, e.km_added) for e in ev] == [(149.0, 159.0, 10.0), (153.0, 160.0, 7.0)]
    assert plan.km_per_bus == (22.0,)                     # 2 周 12 km + 回送 10 km
    assert plan.bus_end_km == (155.0,)                    # 夜、車庫まで回送して 155
    assert plan.min_km_left == 149.0 and plan.bus_min_km_left == (149.0,)


def test_depot_runs_reduce_km_left_and_can_break_range():
    bands = _bands(2)
    base = S.schedule_route(cycle_km=6.0, bands=bands, buses=4, station_charge_min=5)
    dep = S.schedule_route(cycle_km=6.0, bands=bands, buses=4, station_charge_min=5, depot_km=30)
    assert dep.min_km_left < base.min_km_left
    assert all(km >= 30 for km in dep.km_per_bus)
    # 回送が電池より長ければ、どう減らしても足りない
    assert not S.schedule_route(cycle_km=6.0, bands=bands, buses=4, station_charge_min=5, depot_km=400).ok


def test_idle_buses_charge_at_station_with_events():
    bands = [S.Band("am", 6 * 60, 11 * 60, 4, 40.0), S.Band("midday", 11 * 60, 16 * 60, 2, 40.0)]
    plan = S.schedule_route(cycle_km=10.0, bands=bands, buses=4, station_charge_min=2)
    idle = [e for e in plan.charge_events if e.kind == "idle"]
    assert idle and all(11 * 60 <= e.start_min < e.end_min <= 16 * 60 for e in idle)
    assert all(abs(e.km_after - e.km_before - e.km_added) < 1e-9 for e in plan.charge_events)


def test_charger_cap_limits_chargers_in_every_band():
    # 折り返しで 20 分充電すると 10 台で 4 基要る（10 × 20 / 60）。上限 2 基なら 1 便あたり 12 分に減る
    bands = [S.Band("am", 6 * 60, 11 * 60, 10, 60.0), S.Band("midday", 11 * 60, 16 * 60, 4, 60.0)]
    free = S.schedule_route(cycle_km=8.0, bands=bands, buses=10, station_charge_min=20)
    assert free.chargers >= 4
    cap = S.schedule_route(cycle_km=8.0, bands=bands, buses=10, station_charge_min=20, max_chargers=2)
    assert cap.ok and cap.max_chargers == 2
    assert max(cap.chargers_by_band) <= 2
    lay = [e for e in cap.charge_events if e.kind == "layover" and e.start_min < 11 * 60]
    assert max(e.end_min - e.start_min for e in lay) == 12.0


def test_offset_shifts_departures_and_charging():
    # 発車を 7 分ずらすと、便と折り返しの充電が 7 分あとになる（便の数・電池は同じ）
    bands = [S.Band("am", 6 * 60, 7 * 60, 1, 30.0)]
    a = S.schedule_route(cycle_km=6.0, bands=bands, buses=1, station_charge_min=5, range_km=160)
    b = S.schedule_route(cycle_km=6.0, bands=bands, buses=1, station_charge_min=5, range_km=160, offset_min=7)
    assert [t for _, t in b.departures] == [t + 7 for _, t in a.departures]
    assert [e.start_min for e in b.charge_events] == [e.start_min + 7 for e in a.charge_events]
    assert b.offset_min == 7 and b.min_km_left == a.min_km_left


def test_shared_chargers_only_use_free_time():
    # 駅の端の充電器 1 基を、先に決めた路線が 385〜390 分に使っている → この路線の 1 回目の折り返し（385〜390）は
    # 充電できず、2 回目（415〜420）だけ充電する。2 基なら両方できる
    bands = [S.Band("am", 6 * 60, 7 * 60, 1, 30.0)]
    one = S.schedule_route(cycle_km=6.0, bands=bands, buses=1, station_charge_min=5, range_km=160,
                           shared_busy=[(385.0, 390.0)], shared_cap=1)
    assert [(e.start_min, e.end_min) for e in one.charge_events] == [(415.0, 420.0)]
    # 先の路線が 385〜388 分に使っていれば、空いている末尾の 2 分（388〜390）だけ充電する
    part = S.schedule_route(cycle_km=6.0, bands=bands, buses=1, station_charge_min=5, range_km=160,
                            shared_busy=[(385.0, 388.0)], shared_cap=1)
    assert [(e.start_min, e.end_min) for e in part.charge_events][0] == (388.0, 390.0)
    two = S.schedule_route(cycle_km=6.0, bands=bands, buses=1, station_charge_min=5, range_km=160,
                           shared_busy=[(385.0, 390.0)], shared_cap=2)
    assert len(two.charge_events) == 2


def test_offset_does_not_widen_gap_at_band_boundary():
    # 発車を 15 分ずらしても、時間帯の境目で便と便の間は運行間隔（20 分）を超えない
    bands = [S.Band("am", 6 * 60, 8 * 60, 2, 40.0), S.Band("pm", 8 * 60, 10 * 60, 2, 40.0)]
    plan = S.schedule_route(cycle_km=6.0, bands=bands, buses=2, station_charge_min=5, range_km=160, offset_min=15)
    t = [d for _, d in plan.departures]
    assert max(b - a for a, b in zip(t[:-1], t[1:], strict=True)) <= 20.0 + 1e-9
