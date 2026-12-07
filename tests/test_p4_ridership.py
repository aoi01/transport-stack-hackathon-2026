"""tsh.p4_ridership のテスト（データを読まない計算の部分）。"""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from tsh import p4_ridership as RD


def test_station_rates_home_share_and_cap():
    demand = pd.Series([100.0, 1000.0, 50.0], index=[1, 2, 3])
    pop = pd.Series([1000.0, 1000.0, 0.0], index=[1, 2, 3])
    u = RD.station_rates(demand, pop, home_share=0.5, cap=None)
    assert u.tolist() == pytest.approx([0.05, 0.5, 0.0])        # 人のいない駅は 0
    # 市の平均 = (100 + 1000) / 2000 = 0.55、上限 2 倍 = 1.1 → 駅 2（1.0）は頭打ちにならない。1 倍なら 0.55
    assert RD.station_rates(demand, pop, home_share=0.5, cap=1.0).tolist() == pytest.approx([0.05, 0.275, 0.0])


def test_walk_prob_is_linear_between_thresholds():
    p = RD.walk_prob(np.array([0, 500, 750, 1000, 2000]), d0=1000, d_all=500)
    assert p.tolist() == pytest.approx([1, 1, 0.5, 0, 0])


def test_calibrate_walk_matches_target_share():
    d = np.array([250.0, 750.0, 1250.0, 1750.0])
    pop = np.ones(4)
    d0 = RD.calibrate_walk(d, pop, walk_share=0.5, d_all=500)
    share = (RD.walk_prob(d, d0, 500) * pop).sum() / pop.sum()
    assert share == pytest.approx(0.5, abs=1e-6)
    # 近くに住む人だけで目標を超えるなら d_all のまま
    assert RD.calibrate_walk(d, pop, walk_share=0.2, d_all=500) == 500


def test_cover_weights_split_shared_cells():
    w = RD.cover_weights({"a": np.array([1, 2]), "b": np.array([2, 3])})
    assert w["a"].tolist() == [1.0, 0.5]
    assert w["b"].tolist() == [0.5, 1.0]
    assert RD.cover_weights({}) == {}


def test_rider_weight_excludes_walkers_and_far_stations():
    d_near = np.array([300.0, 2000.0, 2000.0])
    d_route = np.array([300.0, 2500.0, 3500.0])           # 3 つ目は路線の駅が 1.5 km 遠回り
    assert RD.rider_weight(d_near, d_route, d0=1200).tolist() == [0.0, 1.0, 0.0]


def test_route_potential_formula():
    # 100 人 × 等分 0.5 × 歩かない 1 × u 0.2 × φ 0.2 = 2
    assert RD.route_potential(np.array([100.0]), np.array([0.5]), np.array([1.0]), 0.2, 0.2) == pytest.approx(2.0)


def test_hourly_split_normalises_whole_day_and_keeps_service_hours():
    ent = pd.Series([10.0, 30.0, 0.0], index=[5, 8, 18])
    ext = pd.Series([0.0, 10.0, 50.0], index=[5, 8, 18])
    x = RD.hourly_split(ent, ext, hours=range(6, 22))
    assert x.loc[8, "to_station"] == pytest.approx(0.3)     # 1 日 100 のうち 30
    assert x.loc[18, "from_station"] == pytest.approx(0.5)
    assert x.to_numpy().sum() == pytest.approx(0.9)         # 5 時の 10 は運行時間の外
    assert RD.hourly_split(ent * 0, ext * 0).to_numpy().sum() == 0


def test_band_loads_peak_direction_and_load_factor():
    split = pd.DataFrame({"to_station": [0.1, 0.0], "from_station": [0.02, 0.2]}, index=[8, 18])
    bands = pd.DataFrame({"band": ["am", "pm"], "start_h": [8, 16], "end_h": [11, 20], "headway_min": [10.0, 20.0]})
    bl = RD.band_loads(1000.0, split, bands, capacity=50)
    assert bl.dir_riders_per_hour.tolist() == pytest.approx([100.0, 200.0])
    assert bl.load_per_departure.tolist() == pytest.approx([100 * 10 / 60, 200 * 20 / 60])
    assert bl.load_factor.iloc[1] == pytest.approx(200 * 20 / 60 / 50)


def test_efficiency_flag():
    hw_low = pd.Series([10.0, 20.0])
    hw_floor = pd.Series([29.0, 30.0])      # 最低限（F.MAX_HEADWAY = 30 分）近く
    assert RD.efficiency_flag(pd.Series([0.1, 1.2]), hw_low) == "too_low"
    assert RD.efficiency_flag(pd.Series([0.1, 0.2]), hw_low) == "too_high"
    assert RD.efficiency_flag(pd.Series([0.1, 0.2]), hw_floor) == "floor"
    assert RD.efficiency_flag(pd.Series([0.5, 0.8]), hw_low) == "ok"


def test_demand_shares_and_weighted_share():
    station = np.array([1, 1, 1, 2, -1])
    pop = np.array([10.0, 30.0, 60.0, 50.0, 99.0])
    near = np.array([True, True, False, False, True])
    unserved = np.array([False, True, True, True, True])
    rw = np.array([0.0, 1.0, 1.0, 0.5, 1.0])
    x = RD.demand_shares(station, pop, near, unserved, rw, [1, 2])
    a = x.set_index("stop_id")
    assert a.loc[1, "share_near_feeder"] == pytest.approx(0.4)
    assert a.loc[1, "share_near_feeder_new"] == pytest.approx(0.3)
    assert a.loc[1, "share_near_feeder_no_walk"] == pytest.approx(0.3)
    assert a.loc[2, "share_near_feeder"] == 0.0
    df = x.assign(home_demand=[100.0, 300.0])
    assert RD.weighted_share(df, "share_near_feeder") == pytest.approx(0.1)
