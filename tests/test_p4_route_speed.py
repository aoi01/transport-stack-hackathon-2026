"""tsh.p4_route_speed のテスト（路線が通る道の GPS の速さ）。"""
from __future__ import annotations

import networkx as nx
import numpy as np
import pandas as pd
import pytest
from scipy import sparse

from tsh import p4_route_speed as RS


def test_angle_diff_directed_and_axis():
    assert RS.angle_diff(10, 350) == pytest.approx(20)
    assert RS.angle_diff(0, 180) == pytest.approx(180)
    assert RS.angle_diff(0, 180, directed=False) == pytest.approx(0)
    assert RS.angle_diff(0, 100, directed=False) == pytest.approx(80)


def test_seg_dist_and_position():
    d, t = RS.seg_dist(np.array([5.0, -3.0]), np.array([4.0, 0.0]), 0.0, 0.0, 10.0, 0.0)
    assert d[0] == pytest.approx(4) and t[0] == pytest.approx(0.5)
    assert d[1] == pytest.approx(3) and t[1] < 0


def test_pace_from_clips_outliers():
    p = RS.pace_from([1000, 1000, 1000, 0], [100, 3600, 10, 50])     # 36, 1, 360 km/h, 長さ 0
    assert p[0] == pytest.approx(3.6 / 36)
    assert p[1] == pytest.approx(3.6 / RS.V_MIN)                       # 遅すぎ → 5 km/h
    assert p[2] == pytest.approx(3.6 / RS.V_MAX)                       # 速すぎ → 60 km/h
    assert np.isnan(p[3])


def test_blend_pace_weights_by_count_and_falls_back():
    out = RS.blend_pace(np.array([0.2, np.nan]), np.array([20.0, 50.0]), 0.4, n_prior=20)
    assert out[0] == pytest.approx(0.3)          # 件数が prior と同じ → 半々
    assert out[1] == pytest.approx(0.4)          # GPS 無し → 駅まわり


def test_run_minutes_is_harmonic():
    # 1 km を 30 km/h、1 km を 10 km/h → 2 + 6 = 8 分（平均の速さ 20 km/h なら 6 分になってしまう）
    m = RS.run_minutes([1000, 1000], np.array([[3.6 / 30], [3.6 / 10]]))
    assert m[0] == pytest.approx(8.0)


def test_slow_ratio_quantile_over_days():
    rho = np.array([[1.0], [1.0], [1.0], [1.0], [1.2], [1.0], [1.0], [1.0], [1.0], [2.0]])
    r = RS.slow_ratio(rho, q=0.85, min_days=5)
    assert r[0] == pytest.approx(np.quantile(rho[:, 0], 0.85) / 1.0)
    assert np.isnan(RS.slow_ratio(rho[:3], min_days=5)[0])
    assert RS.slow_ratio(np.full((6, 1), 0.9))[0] == 1.0             # 1 未満は 1


def test_day_ratio_uses_only_observed_edges_and_share():
    L = [100.0, 100.0]
    med = np.array([[0.2], [0.4]])
    day = np.array([[[0.3], [0.2]], [[np.nan], [np.nan]]])    # 辺 × 日 × 時
    r = RS.day_ratio(L, day, med, min_share=0.3)
    assert r[0, 0] == pytest.approx(0.3 / 0.2)                 # 日 0 は辺 0 だけ（長さの 50%）
    assert r[1, 0] == pytest.approx(0.2 / 0.2)
    assert np.isnan(RS.day_ratio(L, day, med, min_share=0.6)[0, 0])


def test_daily_route_quantile_smaller_than_sum_of_edge_quantiles():
    """辺どうしが連動しないとき、日ごとの路線の時間の 85% は辺ごとの 85% の和より小さい。"""
    rng = np.random.default_rng(0)
    pdays = 0.2 * (1 + rng.exponential(0.3, size=(30, 40, 1)))        # 30 辺 × 40 日
    med = np.median(pdays, axis=1)
    route = RS.slow_ratio(RS.day_ratio(np.ones(30), pdays, med))[0]
    edge = np.array([RS.slow_ratio(pdays[i])[0] for i in range(30)]).mean()
    assert 1.0 < route < edge


def test_match_edges_axis_and_direction():
    exy = np.array([[0, 5, 40, 5],        # 区間に沿って同じ向き
                    [40, 5, 0, 5],        # 逆向き
                    [20, -20, 20, 20],    # 直交
                    [0, 100, 40, 100]])   # 遠い
    lxy = np.array([[-50.0, 0.0, 150.0, 0.0]])
    m = RS.match_edges(exy.astype(float), lxy)
    got = dict(zip(m.edge, m.same_dir, strict=True))
    assert got == {0: True, 1: False}


def _toy_model() -> RS.SpeedModel:
    g = nx.DiGraph([(0, 1), (1, 0), (1, 2)])
    index = {e: i for i, e in enumerate(g.edges())}
    pace_dir = np.full((3, 24), np.nan)
    pace_dir[index[(0, 1)]] = 3.6 / 30
    pace_dir[index[(1, 0)]] = 3.6 / 10
    pace_any = np.full((3, 24), np.nan)
    pace_any[index[(0, 1)]] = pace_any[index[(1, 0)]] = 3.6 / 15
    n = np.full((3, 24), 1e9)
    empty = sparse.csr_matrix((3, 1))
    return RS.SpeedModel(index, pd.DataFrame(), empty, empty,
                         {True: (pace_dir, n), False: (pace_any, n)})


def test_route_time_direction_and_fallback():
    m = _toy_model()
    local = np.full(24, 3.6 / 12)
    out = RS.route_time(m, [(0, 1), (1, 2)], [1000, 1000], local, directed=True)
    assert out["run_min"][18] == pytest.approx(2 + 5)               # 30 km/h + 駅まわり 12 km/h
    assert out["gps_share"][18] == pytest.approx(0.5)
    back = RS.route_time(m, [(1, 0)], [1000], local, directed=True)
    assert back["run_min"][18] == pytest.approx(6)                  # 帰りの向きは 10 km/h
    pooled = RS.route_time(m, [(1, 0)], [1000], local, directed=False)
    assert pooled["run_min"][18] == pytest.approx(4)                # 向きを混ぜると 15 km/h


def test_route_time_slow_ratio_from_daily_link_times():
    links = pd.DataFrame({"from_stop": ["A"], "to_stop": ["B"], "link_m": [1000.0],
                          "ax": [0.0], "ay": [0.0], "bx": [1000.0], "by": [0.0], "link": [0]})
    a = sparse.csr_matrix(np.ones((1, 1)))
    pace = np.full((1, 24), np.nan)
    pace[0, 18] = 0.2                                              # 中央値 1000 m を 200 秒
    model = RS.SpeedModel({(0, 1): 0}, links, a, a, {True: (pace, np.full((1, 24), 1e9)),
                                                     False: (pace, np.full((1, 24), 1e9))})
    secs = [200.0] * 8 + [300.0, 400.0]                              # 10 日、2 日だけ遅い
    ldh = pd.DataFrame({"from_stop": "A", "to_stop": "B", "date": pd.date_range("2026-10-01", periods=10),
                        "hr": 18, "sec": secs, "n": 5})
    out = RS.route_time(model, [(0, 1)], [1000.0], np.full(24, 0.3), True, ldh, np.full(24, 1.5))
    expect = np.quantile(np.array(secs) / 200, 0.85) / np.median(np.array(secs) / 200)
    assert out["run_min"][18] == pytest.approx(200 / 60)
    assert out["slow"][18] == pytest.approx(expect)
    assert out["slow"][8] == pytest.approx(1.5)                      # 観測の無い時間は駅まわりの比
