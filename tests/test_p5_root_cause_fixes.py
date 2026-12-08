"""docs/p5_root_cause_ja.md の直し（定員・座標・場合分け・時間帯つき事前分布・券の補修）のテスト。"""
from __future__ import annotations

from datetime import date

import numpy as np
import pandas as pd
import pytest

from tsh import bus_capacity as B
from tsh import crowding as K
from tsh import metro as M
from tsh import metro_estimate as E
from test_metro import _gtfs


def test_narrow_car_capacity_and_seat_share():
    assert M.CAPACITY["GREEN"] == 1030 and M.CAPACITY["VIOLET"] == 1567
    assert M.CAPACITY["BLUE"] == 8 * M.PER_COACH
    assert M.seats_share("GREEN") == pytest.approx(200 / 1030)
    assert M.seats_share("BLUE") == pytest.approx(M.METRO_SEATS_SHARE)


def test_fix_stop_coords_moves_named_station():
    stops = pd.DataFrame({"stop_id": [1, 2], "stop_name": ["Adarsh Nagar", "Azadpur"],
                          "stop_lat": [28.69, 28.70], "stop_lon": [77.20, 77.17]})
    out = M.fix_stop_coords(stops)
    assert (out.stop_lat[0], out.stop_lon[0]) == M.STOP_COORD_FIXES["Adarsh Nagar"]
    assert out.stop_lat[1] == 28.70
    assert stops.stop_lat[0] == 28.69                     # 元の表は変えない


def test_segment_length_uses_coordinates():
    stops = pd.DataFrame({"stop_id": [1, 2], "stop_lat": [28.60, 28.61], "stop_lon": [77.2, 77.2]})
    edges = pd.DataFrame({"from_stop": [1], "to_stop": [2]})
    assert M.segment_length_m(stops, edges).iloc[0] == pytest.approx(1105.4, rel=1e-3)


def test_scale_frequency_only_named_segments_both_ways():
    g = _gtfs()
    net = M.Network.from_gtfs(g, service="weekday")
    out = M.scale_frequency(net.frequency, g["stops"], "RED", (("Alpha", "Beta"),), 0.5)
    r = out.set_index(["line", "from_stop", "to_stop", "hour"]).trains
    assert r[("RED", 1, 2, 8)] == pytest.approx(3.0) and r[("RED", 2, 1, 8)] == pytest.approx(3.0)
    assert r[("RED", 2, 3, 8)] == pytest.approx(6.0)
    with pytest.raises(ValueError):
        M.scale_frequency(net.frequency, g["stops"], "RED", (("Alpha", "Nowhere"),), 0.5)


def test_per_train_uses_line_seat_share_and_keeps_raw():
    net = M.Network.from_gtfs(_gtfs(), service="weekday")
    seg = net.assign(pd.DataFrame([[0, 600.0], [0, 0]], index=[1, 3], columns=[1, 3])).assign(hour=8)
    out = M.per_train(seg, net.frequency)
    row = out[(out.line == "RED") & (out.from_stop == 1) & (out.to_stop == 2)].iloc[0]
    assert row.load_raw == pytest.approx(100.0)
    assert row.capacity == M.CAPACITY["RED"]


def test_mirror_shape_folds_entry_profile():
    ent = pd.DataFrame(0.0, index=range(24), columns=[1])
    ent.loc[8, 1] = 100.0                                   # 8 時台だけ入場
    arr = E.mirror_shape(ent, center=13.0)                  # 8.5 時 → 17.5 時
    assert arr[1].sum() == pytest.approx(1.0)
    assert arr[1].idxmax() == 17
    empty = E.mirror_shape(pd.DataFrame(0.0, index=range(24), columns=[2]))
    assert empty[2].to_numpy() == pytest.approx(np.full(24, 1 / 24))


def test_prior_exit_error_is_zero_when_seed_matches():
    st = [1, 2]
    seed = np.array([[0.0, 1.0], [1.0, 0.0]])
    ent = pd.DataFrame(0.0, index=range(24), columns=st)
    ext = ent.copy()
    ent.loc[8, 1], ext.loc[8, 2] = 50.0, 50.0
    r = E.prior_exit_error(seed, ent, ext, st, None, hours=[8])
    assert r["station_hour_err_%"] == pytest.approx(0.0)
    ext.loc[8, 2], ext.loc[8, 1] = 25.0, 25.0               # 予測 (0, 50)、実際 (25, 25) → 誤差 50 / 50
    assert E.prior_exit_error(seed, ent, ext, st, None, hours=[8])["station_hour_err_%"] == pytest.approx(100.0)


def test_in_period_and_weekday_dates():
    ff = pd.DataFrame({"date": [date(2024, 8, 30), date(2024, 9, 2), date(2024, 9, 7), date(2024, 10, 2)]})
    x = E.in_period(ff, (date(2024, 9, 1), date(2024, 11, 30)))
    assert list(x.date) == [date(2024, 9, 2), date(2024, 9, 7), date(2024, 10, 2)]
    assert E.weekday_dates(x) == [date(2024, 9, 2)]          # 土曜と 10/2（祝日）は外す


def test_bus_capacity_mix_by_route():
    trips = pd.DataFrame({"vehicle_id": ["E1", "E1", "C1", "C1"], "route_id": ["10", "20", "20", "30"]})
    routes = pd.DataFrame({"route_id": ["10", "20", "30"], "route_short_name": ["D-001UP", "55UP", "66UP"]})
    out = B.shares_from_trips(trips, routes).set_index("route_id")
    assert out.share_9m["10"] == 1.0 and out.share_9m["20"] == 0.5 and out.share_9m["30"] == 0.0
    assert out.capacity["10"] == B.CAP_9M and out.capacity["30"] == B.CAP_12M
    assert out.crush["20"] == pytest.approx((B.CAP_9M + B.CAP_12M) / 2 * B.CRUSH_RATIO)


def test_repair_outage_scales_vehicle_tickets_in_window():
    tz = "Asia/Kolkata"
    rows = []
    # 窓の外: 平日 9 時台、車両番号つき 2 人・なし 2 人 → 比 2
    for v in ("V1", None):
        rows.append({"created_at": pd.Timestamp("2026-10-20 09:10", tz=tz), "vehicle_number": v, "pax": 2})
    # 窓の中（10/17 金 13 時台は平日）: 車両番号つき 3 人だけ
    rows.append({"created_at": pd.Timestamp("2026-10-16 13:10", tz=tz), "vehicle_number": "V1", "pax": 1})
    rows.append({"created_at": pd.Timestamp("2026-10-16 13:20", tz=tz), "vehicle_number": None, "pax": 1})
    rows.append({"created_at": pd.Timestamp("2026-10-17 13:10", tz=tz), "vehicle_number": "V2", "pax": 3})
    tk = pd.DataFrame(rows)
    tk["date"] = tk.created_at.dt.date
    tk["hr"] = tk.created_at.dt.hour
    tk["day_type"] = "weekday"
    out = K.repair_outage(tk)
    assert out.pax.iloc[-1] == pytest.approx(6.0)          # 13 時台の比 2 で 3 → 6
    assert out.pax.iloc[:-1].tolist() == [2.0, 2.0, 1.0, 1.0]


def test_flags_reject_unknown(monkeypatch):
    monkeypatch.setenv("TSH_DENOM", "timetable")
    with pytest.raises(ValueError):
        K.denominator_mode()
