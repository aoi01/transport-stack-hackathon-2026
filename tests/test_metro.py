"""tsh.metro のテスト。小さな架空の路線網で確かめる。

路線網（駅 1〜5）:
    RED : 1 — 2 — 3   （両方向）
    BLUE:     2 — 4 — 5（両方向）
駅 2 が乗り換え駅。
"""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from tsh import metro as M


def _gtfs() -> dict[str, pd.DataFrame]:
    stops = pd.DataFrame({
        "stop_id": [1, 2, 3, 4, 5],
        "stop_name": ["Alpha", "Beta", "Gamma", "Delta", "Epsilon"],
        "stop_lat": [28.60, 28.61, 28.62, 28.61, 28.61],
        "stop_lon": [77.20, 77.21, 77.22, 77.23, 77.25],
    })
    routes = pd.DataFrame({
        "route_id": [10, 11, 20, 21],
        "route_short_name": ["R_AG", "R_AG_R", "B_BE", "B_BE_R"],
        "route_long_name": ["RED_Alpha to Gamma", "RED_Gamma to Alpha",
                            "BLUE_Beta to Epsilon", "BLUE_Epsilon to Beta"],
    })
    trips, times = [], []
    tid = 0

    def add(route_id, seq, start_s, run_s, n, headway_s):
        nonlocal tid
        for k in range(n):
            t0 = start_s + k * headway_s
            trips.append({"route_id": route_id, "service_id": "weekday", "trip_id": tid})
            for i, sid in enumerate(seq):
                t = t0 + i * run_s
                hh = f"{t // 3600:02d}:{t % 3600 // 60:02d}:{t % 60:02d}"
                times.append({"trip_id": tid, "arrival_time": hh, "departure_time": hh,
                              "stop_id": sid, "stop_sequence": i})
            tid += 1

    # 8時台に RED は 6 本ずつ（10 分間隔）、BLUE は 4 本ずつ（15 分間隔）
    add(10, [1, 2, 3], 8 * 3600, 120, 6, 600)
    add(11, [3, 2, 1], 8 * 3600, 120, 6, 600)
    add(20, [2, 4, 5], 8 * 3600, 180, 4, 900)
    add(21, [5, 4, 2], 8 * 3600, 180, 4, 900)
    # 土曜の便（平日の集計に混ざらないこと）
    trips.append({"route_id": 10, "service_id": "saturday", "trip_id": tid})
    times.append({"trip_id": tid, "arrival_time": "08:00:00", "departure_time": "08:00:00",
                  "stop_id": 1, "stop_sequence": 0})
    times.append({"trip_id": tid, "arrival_time": "08:02:00", "departure_time": "08:02:00",
                  "stop_id": 2, "stop_sequence": 1})
    return {"stops": stops, "routes": routes, "trips": pd.DataFrame(trips),
            "stop_times": pd.DataFrame(times)}


def test_line_name_separates_red_and_rapid():
    assert M.line_name("RED_Rithala to Dilshad Garden") == "RED"
    assert M.line_name("RAPID_Phase 3 (Rapid Metro) to Sector 55-56 (Rapid Metro)") == "RAPID"
    assert M.line_name("ORANGE/AIRPORT_Dwarka Sector - 21 to New Delhi") == "ORANGE/AIRPORT"


def test_gtfs_time_past_midnight():
    assert M.gtfs_seconds("25:13:01") == 25 * 3600 + 13 * 60 + 1


def test_edges_are_directed_with_median_run_time():
    e = M.build_edges(_gtfs(), service="weekday")
    red = e[(e.line == "RED") & (e.from_stop == 1) & (e.to_stop == 2)]
    assert len(red) == 1
    assert red.run_s.iloc[0] == 120
    # 逆向きは別の辺
    assert len(e[(e.line == "RED") & (e.from_stop == 2) & (e.to_stop == 1)]) == 1
    # 路線 × 向き × 区間で一意
    assert not e.duplicated(["line", "from_stop", "to_stop"]).any()


def test_frequency_counts_trains_per_hour_weekday_only():
    f = M.segment_frequency(_gtfs(), service="weekday")
    red8 = f[(f.line == "RED") & (f.from_stop == 1) & (f.to_stop == 2) & (f.hour == 8)]
    assert red8.trains.iloc[0] == 6  # 土曜の 1 本は入らない
    blue8 = f[(f.line == "BLUE") & (f.from_stop == 2) & (f.to_stop == 4) & (f.hour == 8)]
    assert blue8.trains.iloc[0] == 4


def test_service_fix_treats_mislabelled_route_as_weekday():
    g = _gtfs()
    # 土曜の便（route 10 = R_AG）を平日として扱う補正
    plain = M.segment_frequency(g, service="weekday")
    fixed = M.segment_frequency(g, service="weekday", service_fixes={"R_AG": "weekday"})
    key = (plain.line == "RED") & (plain.from_stop == 1) & (plain.to_stop == 2) & (plain.hour == 8)
    fkey = (fixed.line == "RED") & (fixed.from_stop == 1) & (fixed.to_stop == 2) & (fixed.hour == 8)
    assert plain[key].trains.iloc[0] == 6
    assert fixed[fkey].trains.iloc[0] == 7


def test_shortest_path_transfers_at_interchange():
    net = M.Network.from_gtfs(_gtfs(), service="weekday", transfer_penalty_s=300)
    path = net.path(1, 5)
    assert [(p.line, p.from_stop, p.to_stop) for p in path] == [
        ("RED", 1, 2), ("BLUE", 2, 4), ("BLUE", 4, 5)]
    assert net.path(3, 3) == []


def test_walk_link_connects_separate_stations():
    g = _gtfs()
    # 駅 6 — 7 だけの GREEN 線を足す。駅 6 は駅 3 の近く（別の駅 ID、歩いて乗り換え）
    g["stops"] = pd.concat([g["stops"], pd.DataFrame({
        "stop_id": [6, 7], "stop_name": ["Zeta", "Eta"],
        "stop_lat": [28.62, 28.63], "stop_lon": [77.221, 77.23]})], ignore_index=True)
    g["routes"] = pd.concat([g["routes"], pd.DataFrame({
        "route_id": [30], "route_short_name": ["G_ZE"], "route_long_name": ["GREEN_Zeta to Eta"]})],
        ignore_index=True)
    tid = int(g["trips"].trip_id.max()) + 1
    g["trips"] = pd.concat([g["trips"], pd.DataFrame(
        {"route_id": [30], "service_id": ["weekday"], "trip_id": [tid]})], ignore_index=True)
    g["stop_times"] = pd.concat([g["stop_times"], pd.DataFrame({
        "trip_id": [tid, tid], "arrival_time": ["08:00:00", "08:03:00"],
        "departure_time": ["08:00:00", "08:03:00"], "stop_id": [6, 7], "stop_sequence": [0, 1]})],
        ignore_index=True)
    without = M.Network.from_gtfs(g, service="weekday", walk_links=())
    assert without.path(1, 7) == []
    net = M.Network.from_gtfs(g, service="weekday", walk_links=(("Gamma", "Zeta", 240),))
    assert [(p.line, p.from_stop, p.to_stop) for p in net.path(1, 7)] == [
        ("RED", 1, 2), ("RED", 2, 3), ("GREEN", 6, 7)]


def test_walk_link_with_unknown_name_fails_loudly():
    with pytest.raises(ValueError, match="Nowhere"):
        M.Network.from_gtfs(_gtfs(), service="weekday", walk_links=(("Alpha", "Nowhere", 60),))


def test_assign_puts_flow_on_each_segment_in_direction():
    net = M.Network.from_gtfs(_gtfs(), service="weekday", transfer_penalty_s=300)
    stations = net.stations
    od = pd.DataFrame(0.0, index=stations, columns=stations)
    od.loc[1, 5] = 100.0
    od.loc[3, 1] = 40.0
    load = net.assign(od).set_index(["line", "from_stop", "to_stop"]).load
    assert load[("RED", 1, 2)] == 100
    assert load[("BLUE", 2, 4)] == 100
    assert load[("BLUE", 4, 5)] == 100
    assert load[("RED", 3, 2)] == 40
    assert load[("RED", 2, 1)] == 40
    # 流れていない区間は 0
    assert load[("RED", 2, 3)] == 0


def test_ipf_matches_margins_and_keeps_seed_zeros():
    seed = np.array([[0.0, 2.0, 1.0],
                     [3.0, 0.0, 1.0],
                     [1.0, 1.0, 0.0]])
    rows = np.array([30.0, 40.0, 30.0])
    cols = np.array([35.0, 35.0, 30.0])
    out = M.ipf(seed, rows, cols)
    np.testing.assert_allclose(out.sum(axis=1), rows, rtol=1e-6)
    np.testing.assert_allclose(out.sum(axis=0), cols, rtol=1e-6)
    assert np.all(out[np.diag_indices(3)] == 0)


def test_ipf_rescales_when_margin_totals_differ():
    seed = np.ones((2, 2))
    out = M.ipf(seed, np.array([10.0, 10.0]), np.array([5.0, 5.0]))
    # 入場と出場の合計が違うときは入場の合計に合わせる
    assert out.sum() == pytest.approx(20.0)
    np.testing.assert_allclose(out.sum(axis=1), [10.0, 10.0], rtol=1e-6)


def test_ipf_rejects_bad_shapes():
    with pytest.raises(ValueError):
        M.ipf(np.ones((2, 2)), np.ones(3), np.ones(2))


def test_crowding_level_uses_capacity():
    assert M.crowding_level(0.4) == "seats"
    assert M.crowding_level(0.9) == "standing"
    assert M.crowding_level(1.3) == "crowded"


def test_per_train_load_divides_by_frequency():
    net = M.Network.from_gtfs(_gtfs(), service="weekday", transfer_penalty_s=300)
    od = pd.DataFrame(0.0, index=net.stations, columns=net.stations)
    od.loc[1, 3] = 600.0
    seg = net.assign(od).assign(hour=8)
    out = M.per_train(seg, net.frequency, capacity={"RED": 1000, "BLUE": 1000})
    row = out[(out.line == "RED") & (out.from_stop == 1) & (out.to_stop == 2)].iloc[0]
    assert row.trains == 6
    assert row.load_per_train == pytest.approx(100.0)
    assert row.fullness == pytest.approx(0.1)
    assert row.level == "seats"


def _two_route_gtfs() -> dict[str, pd.DataFrame]:
    """駅 1 から駅 4 へ、同じ所要時間の 2 つの経路（どちらも乗り換え 1 回）。
    RED 1→2、BLUE 2→4（駅 2 で乗り換え） / GREEN 1→3、PINK 3→4（駅 3 で乗り換え）"""
    stops = pd.DataFrame({"stop_id": [1, 2, 3, 4], "stop_name": ["A", "B", "C", "D"],
                          "stop_lat": [28.6] * 4, "stop_lon": [77.2, 77.21, 77.22, 77.23]})
    names = {10: "RED_1 to 2", 20: "BLUE_2 to 4", 30: "GREEN_1 to 3", 40: "PINK_3 to 4"}
    routes = pd.DataFrame({"route_id": list(names), "route_short_name": [f"X{r}" for r in names],
                           "route_long_name": list(names.values())})
    seqs = {10: [1, 2], 20: [2, 4], 30: [1, 3], 40: [3, 4]}
    trips, times = [], []
    for tid, (rid, seq) in enumerate(seqs.items()):
        trips.append({"route_id": rid, "service_id": "weekday", "trip_id": tid})
        for k, sid in enumerate(seq):
            hh = f"08:{k * 5:02d}:00"
            times.append({"trip_id": tid, "arrival_time": hh, "departure_time": hh, "stop_id": sid,
                          "stop_sequence": k})
    return {"stops": stops, "routes": routes, "trips": pd.DataFrame(trips), "stop_times": pd.DataFrame(times)}


def _od(net, o, d, n) -> pd.DataFrame:
    od = pd.DataFrame(0.0, index=net.stations, columns=net.stations)
    od.loc[o, d] = n
    return od


def test_single_path_by_default_puts_all_flow_on_one_route():
    net = M.Network.from_gtfs(_two_route_gtfs(), service="weekday")
    load = net.assign(_od(net, 1, 4, 100.0)).set_index("line").load
    assert sorted([load["RED"], load["GREEN"]]) == [0.0, 100.0]


def test_alternatives_split_equal_paths_evenly():
    net = M.Network.from_gtfs(_two_route_gtfs(), service="weekday", alternatives=3)
    load = net.assign(_od(net, 1, 4, 100.0)).set_index("line").load
    assert load["RED"] == pytest.approx(50.0) and load["GREEN"] == pytest.approx(50.0)
    assert load["BLUE"] == pytest.approx(50.0) and load["PINK"] == pytest.approx(50.0)
    # 1 本の経路を返す path() は、いちばん多く乗る経路（同じなら最短）
    assert len(net.path(1, 4)) == 2


def test_alternatives_ignore_much_slower_paths():
    g = _two_route_gtfs()
    # GREEN を 30 分に遅くする → 最速より 10 分以上遅いので使わない
    st = g["stop_times"]
    slow = (st.trip_id == 2) & (st.stop_id == 3)
    g["stop_times"] = st.assign(arrival_time=np.where(slow, "08:30:00", st.arrival_time),
                                departure_time=np.where(slow, "08:30:00", st.departure_time))
    net = M.Network.from_gtfs(g, service="weekday", alternatives=3)
    load = net.assign(_od(net, 1, 4, 100.0)).set_index("line").load
    assert load["RED"] == pytest.approx(100.0) and load["GREEN"] == pytest.approx(0.0)


def test_alternatives_keep_direct_trips_on_one_path():
    # 乗り換えの無い移動（1→2）は振り分けない
    net = M.Network.from_gtfs(_two_route_gtfs(), service="weekday", alternatives=3)
    load = net.assign(_od(net, 1, 2, 10.0)).set_index("line").load
    assert load["RED"] == pytest.approx(10.0)


def test_logit_shares():
    s = M.logit_shares(np.array([600.0, 660.0, 1200.0]), theta_per_min=0.5, max_extra_s=300)
    assert s[2] == 0.0                                   # 10 分遅い経路は外す
    assert s[0] > s[1] > 0 and s.sum() == pytest.approx(1.0)
    assert s[0] / s[1] == pytest.approx(np.exp(0.5), rel=1e-6)   # 1 分の差で e^0.5 倍


def test_crowding_level_with_seat_share():
    # メトロは座席が定員の約 17% なので、定員の 30% でも立つ
    assert M.crowding_level(0.3, seats_share=M.METRO_SEATS_SHARE) == "standing"
    assert M.crowding_level(0.1, seats_share=M.METRO_SEATS_SHARE) == "seats"


def test_per_train_caps_at_crush_and_flags():
    net = M.Network.from_gtfs(_gtfs(), service="weekday", transfer_penalty_s=300)
    od = pd.DataFrame(0.0, index=net.stations, columns=net.stations)
    od.loc[1, 3] = 60_000.0                                  # 6 本で割ると 1 万人/列車
    seg = net.assign(od).assign(hour=8)
    out = M.per_train(seg, net.frequency, capacity={"RED": 1000, "BLUE": 1000})
    row = out[(out.line == "RED") & (out.from_stop == 1) & (out.to_stop == 2)].iloc[0]
    assert row.capped
    assert row.load_per_train == pytest.approx(1000 * M.METRO_CRUSH_SHARE)
    assert row.level == "crowded"
