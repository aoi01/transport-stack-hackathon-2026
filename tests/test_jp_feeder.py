"""日本版（横浜市）駅フィーダー EV バスの部品のテスト（データ不要の純粋な関数だけ）。"""
import numpy as np
import pytest

from tsh import jp_access as A
from tsh import jp_data as D
from tsh import jp_plan as P


def test_mesh250_bounds_and_code_roundtrip():
    for code in ["5339000541", "5339459244", "5239770413", "5339354123"]:
        w, s, e, n = D.mesh250_bounds(code)
        assert A.mesh250_code([(w + e) / 2], [(s + n) / 2])[0] == code
        # 250 m メッシュは 緯度 7.5 秒 × 経度 11.25 秒
        assert n - s == pytest.approx(7.5 / 3600)
        assert e - w == pytest.approx(11.25 / 3600)


def test_mesh250_quadrants():
    # 4 次の 1 = 南西、2 = 南東、3 = 北西、4 = 北東
    w1, s1, _, _ = D.mesh250_bounds("5339000011")
    w2, s2, _, _ = D.mesh250_bounds("5339000021")
    w3, s3, _, _ = D.mesh250_bounds("5339000031")
    assert w2 > w1 and s2 == s1
    assert s3 > s1 and w3 == w1
    with pytest.raises(ValueError):
        D.mesh250_bounds("533900")


def test_decode_dem_png():
    px = np.array([[[0, 0, 100], [0x80, 0, 0], [0xFF, 0xFF, 0xFF]]], dtype=np.uint8)
    h = D.decode_dem_png(px)
    assert h[0, 0] == pytest.approx(1.0)          # x = 100 → 1.00 m
    assert np.isnan(h[0, 1])                      # 2^23 は無効
    assert h[0, 2] == pytest.approx(-0.01)        # 2^24 − 1 → −0.01 m


def test_tobler_and_slope_factor():
    assert A.tobler_kmh(-0.05) == pytest.approx(6.0)
    assert A.slope_factor(0.0) == pytest.approx(1.0)
    f = A.slope_factor(np.array([0.05, 0.10, -0.05, 0.5]))
    assert f[0] > 1.0 and f[1] > f[0]            # 登りほど長く感じる
    assert f[2] < 1.0                             # 緩い下りは少し速い
    assert f[3] == pytest.approx(A.slope_factor(A.MAX_GRADE))   # 勾配は切る


def test_far_summary():
    pop = np.array([10.0, 20.0, 30.0, 40.0])
    dist = np.array([100.0, 350.0, 450.0, np.inf])
    s = A.far_summary(pop, dist, (300, 400))
    assert s["far_300"]["people"] == 90 and s["far_400"]["people"] == 70
    assert s["population"] == 100


def _cand(kind="往復", cycle_km=6.0, run_min=25.0):
    return P.Candidate(cid=0, station=0, kind=kind, edges=[], out_km=cycle_km / 2, back_km=cycle_km / 2,
                       cycle_km=cycle_km, run_min=run_min, stop_nodes=np.array([], int), stop_ll=[], far_node=1,
                       dead_end=False, narrow_m=0.0, unknown_major_m=0.0, overlap=0.2, overlap_with="")


def test_operations_battery_and_buses():
    r = P.Rules()
    c = _cand()
    P.operations(c, r, depot_km=4.0)
    assert c.battery_ok
    assert c.buses == int(np.ceil(c.cycle_min / r.headway_min))
    assert c.layover_min >= r.layover_min
    assert c.deficit_kwh <= r.range_km * r.summer_factor * r.kwh_per_km
    # 長い路線は折返しの充電を延ばす
    long_c = _cand(cycle_km=10.0, run_min=45.0)
    P.operations(long_c, r, depot_km=4.0)
    assert long_c.layover_min > c.layover_min


def test_operations_infeasible_battery():
    r = P.Rules(charger_kw=1.0, max_layover_min=8.0)
    c = _cand(cycle_km=10.0, run_min=30.0)
    P.operations(c, r, depot_km=10.0)
    assert not c.battery_ok
    assert not P.checks(c, r)["電池（1日の不足）"]["ok"]


def test_checks_limits():
    r = P.Rules()
    c = _cand()
    P.operations(c, r, depot_km=2.0)
    ck = P.checks(c, r)
    assert all(v["ok"] for v in ck.values())
    c.out_km = 5.5
    assert not P.checks(c, r)["道のり"]["ok"]
    loop = _cand(kind="循環", cycle_km=9.5)
    P.operations(loop, r, depot_km=2.0)
    assert P.checks(loop, r)["道のり"]["ok"]
    loop.overlap = 0.71
    assert not P._feasible(loop, r)


class _Net:
    """_overlap のための小さな網: 辺 0..3、長さ 100 m ずつ。"""
    u = np.array([0, 1, 2, 3])
    v = np.array([1, 2, 3, 4])
    length = np.array([100.0, 100.0, 100.0, 100.0])
    systems = [{7}, {7}, set(), {9}]


def test_overlap_both_directions():
    net = _Net()
    # 候補は辺 0,1,2（300 m）。系統 7 とは 200 m 共有 → 候補側 2/3、系統側 200/200 = 1.0（両方向の大きい方）
    ov, who = P._overlap(net, [0, 1, 2], {7: 200.0, 9: 100.0})
    assert who == 7 and ov == pytest.approx(1.0)
    # 系統の道が長ければ候補側の割合
    ov, _ = P._overlap(net, [0, 1, 2], {7: 1000.0, 9: 100.0})
    assert ov == pytest.approx(2 / 3)
    # 往復で同じ道を 2 回通っても道のりは 1 回だけ数える
    ov2, _ = P._overlap(net, [0, 1, 2, 2, 1, 0], {7: 1000.0, 9: 100.0})
    assert ov2 == pytest.approx(2 / 3)


def test_solve_budget_and_chargers():
    r = P.Rules(max_chargers=1)
    w = np.array([0.0, 50.0, 40.0, 30.0, 10.0])
    cands = []
    for i, (cov, buses, st) in enumerate([([1, 2], 2, 0), ([2, 3], 1, 1), ([3, 4], 1, 0), ([4], 1, 2)]):
        c = _cand()
        c.cid, c.station, c.buses, c.chargers = i, st, buses, 1
        c.cover = {"flat": (np.array(cov), np.zeros(len(cov))), "slope": (np.array(cov), np.zeros(len(cov)))}
        cands.append(c)
    out = P.solve(cands, w, "flat", 300, budget=3, rules=r)
    # 駅 0 は 1 本まで（充電器 1 基）。予算 3 台: 候補 0（2 台, 90 人）+ 候補 1（1 台, +30 人）= 120 人
    assert sorted(out["chosen"]) == [0, 1]
    assert out["covered"] == pytest.approx(120.0)
    assert out["gap"] == pytest.approx(0.0, abs=1e-6)
    assert out["buses_used"] <= 3
