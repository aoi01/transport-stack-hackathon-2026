"""tsh.p4_induced のテスト（データを読まない計算の部分）。"""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from tsh import p4_induced as IN

MID = IN.Scenario("t", w_walk=2.0, w_wait=2.0, w_ivt=1.0, boarding_min=5.0, lam_q=50)


def test_decay_is_one_at_station_and_falls():
    g = IN.decay(np.array([0.0, 500.0, 1000.0]), 500.0)
    assert g.tolist() == pytest.approx([1.0, np.exp(-1), np.exp(-2)])


def test_band_population_bins_and_drops_far_or_unassigned():
    idx = np.array([0, 0, 1, 1, -1])
    d = np.array([100.0, 600.0, 300.0, 4000.0, 100.0])
    pop = np.array([1.0, 2.0, 3.0, 4.0, 5.0])
    P, mid = IN.band_population(idx, d, pop, 2, band_m=500, max_m=1000)
    assert mid.tolist() == [250.0, 750.0]
    assert P.tolist() == [[1.0, 2.0], [3.0, 0.0]]       # 4 km の人と駅の無い人は数えない


def test_fit_decay_recovers_lambda_from_synthetic_stations():
    rng = np.random.default_rng(1)
    mid = np.arange(125.0, 3500.0, 250.0)
    P = rng.uniform(100, 5000, size=(60, len(mid)))
    lam = 800.0
    D = 0.6 * P @ IN.decay(mid, lam)
    fit = IN.fit_decay(P, D, mid, cap=1e9)
    assert fit["lam"] == pytest.approx(lam, rel=0.1)
    assert np.exp(fit["beta"][0]) == pytest.approx(0.6, rel=0.1)


def test_fit_decay_absorbs_station_covariate():
    rng = np.random.default_rng(2)
    mid = np.arange(125.0, 3500.0, 250.0)
    P = rng.uniform(100, 5000, size=(80, len(mid)))
    cov = rng.uniform(0, 20, 80)
    D = 0.5 * np.exp(-0.05 * cov) * (P @ IN.decay(mid, 1500.0))
    fit = IN.fit_decay(P, D, mid, cov, cap=1e9)
    assert fit["lam"] == pytest.approx(1500.0, rel=0.1)
    assert fit["beta"][1] == pytest.approx(-0.05, abs=0.005)


def test_bootstrap_lambda_is_reproducible():
    rng = np.random.default_rng(3)
    mid = np.arange(125.0, 3500.0, 250.0)
    P = rng.uniform(100, 5000, size=(30, len(mid)))
    D = P @ IN.decay(mid, 600.0) * rng.lognormal(0, 0.2, 30)
    a = IN.bootstrap_lambda(P, D, mid, n=20, seed=5)
    b = IN.bootstrap_lambda(P, D, mid, n=20, seed=5)
    assert a.tolist() == b.tolist() and len(a) == 20


def test_access_time_and_effective_distance():
    # 歩き 150 m × 1.3 / 75 = 2.6 分 × 2 = 5.2、待ち 10 / 2 × 2 = 10、乗車 6、抵抗 5 → 26.2
    t = IN.access_time(np.array([150.0]), 10.0, np.array([6.0]), MID)
    assert t[0] == pytest.approx(26.2)
    # 歩いて同じ重さ: 26.2 / 2 = 13.1 分 → 13.1 × 75 / 1.3 m
    assert IN.effective_distance(t, MID)[0] == pytest.approx(13.1 * 75 / 1.3)


def test_heavier_walk_weight_shrinks_effective_distance():
    light = IN.Scenario("a", 1.5, 2.0, 1.0, 5.0, 50)
    heavy = IN.Scenario("b", 2.0, 2.0, 1.0, 5.0, 50)
    d = [IN.effective_distance(IN.access_time(np.array([200.0]), 12.0, np.array([5.0]), s), s)[0]
         for s in (light, heavy)]
    assert d[1] < d[0]


def test_induced_uses_only_gains_and_respects_ok():
    pop = np.array([100.0, 100.0, 100.0])
    w = np.array([1.0, 0.5, 1.0])
    d_now = np.array([2000.0, 2000.0, 500.0])
    d_eff = np.array([1000.0, 1000.0, 1000.0])   # 3 番目は今の方が近い → 増えない
    ok = np.array([True, True, True])
    x = IN.induced_uses(pop, w, d_now, d_eff, ok, u=0.2, gbar=0.5, lam=1000.0)
    gain = np.exp(-1) - np.exp(-2)
    assert x.tolist() == pytest.approx([100 * 0.4 * gain, 50 * 0.4 * gain, 0.0])
    ok2 = np.array([False, True, True])
    assert IN.induced_uses(pop, w, d_now, d_eff, ok2, 0.2, 0.5, 1000.0)[0] == 0.0
    assert IN.induced_uses(pop, w, d_now, d_eff, ok, 0.2, 0.0, 1000.0).sum() == 0.0


def test_along_route_km_counts_from_station_end():
    stops = np.array([[0.0, 0.0], [300.0, 0.0], [300.0, 400.0]])
    assert IN.along_route_km(stops, np.array([0.0, 0.0])).tolist() == pytest.approx([0.0, 0.3, 0.7])
    # 駅が最後のバス停の側なら逆から数える
    assert IN.along_route_km(stops, np.array([300.0, 500.0])).tolist() == pytest.approx([0.7, 0.4, 0.0])


def test_floor_split_never_negative():
    x = IN.floor_split(pd.Series([12, 3, 2]), pd.Series([4, 4, 2]))
    assert x.floor_buses.tolist() == [4, 3, 2]
    assert x.demand_buses.tolist() == [8, 0, 0]


def test_wait_and_load():
    riders = pd.Series([300.0, 100.0])
    peak = pd.Series([60.0, 20.0])
    cyc = pd.Series([60.0, 40.0])
    buses = pd.Series([6, 2])
    r = IN.wait_and_load(riders, peak, cyc, buses, capacity=50)
    # 間隔 10 分・20 分 → 待ち 5・10 分、利用者で重み (300×5 + 100×10) / 400 = 6.25
    assert r["mean_wait_min"] == pytest.approx(6.25)
    # 1 便の乗客 60×10/60 = 10、20×20/60 ≈ 6.7 → 最大 10/50
    assert r["max_peak_load_factor"] == pytest.approx(0.2)
    assert r["routes_over_capacity"] == 0 and r["max_headway_min"] == 20.0
