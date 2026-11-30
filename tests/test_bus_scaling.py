"""tsh.bus_scaling のテスト（路線ごとの拡大係数、部分的な寄せ）。"""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from tsh import bus_scaling as S


def _routes() -> pd.DataFrame:
    # 路線 A は電子乗車券が多い（1 便あたり 4 人）、B は少ない（1 人）。便数は同じ
    return pd.DataFrame({"route_id": ["A", "B"], "pax": [400.0, 100.0], "trips": [100.0, 100.0]})


def test_uniform_when_lambda_is_one():
    f = S.route_factors(_routes(), total_boardings=10_000, lam=1.0, prior_trips=0)
    assert f.loc["A"] == pytest.approx(f.loc["B"])
    # 全体が合う: (400 + 100) × 係数 = 10,000
    assert f.loc["A"] == pytest.approx(20.0)


def test_equal_boardings_per_trip_when_lambda_is_zero():
    r = _routes()
    f = S.route_factors(r, total_boardings=10_000, lam=0.0, prior_trips=0)
    boardings = r.set_index("route_id").pax * f
    # どの路線も 1 便あたり同じ乗車人数（50 人）
    assert boardings.loc["A"] == pytest.approx(5_000)
    assert boardings.loc["B"] == pytest.approx(5_000)


def test_total_matches_for_any_lambda():
    r = _routes()
    for lam in (0.0, 0.3, 0.5, 0.8, 1.0):
        f = S.route_factors(r, total_boardings=10_000, lam=lam, prior_trips=0)
        assert (r.set_index("route_id").pax * f).sum() == pytest.approx(10_000)


def test_high_e_ticket_route_gets_smaller_factor():
    f = S.route_factors(_routes(), total_boardings=10_000, lam=0.5, prior_trips=0)
    assert f.loc["A"] < f.loc["B"]


def test_shrinkage_pulls_small_routes_to_the_mean():
    r = pd.DataFrame({"route_id": ["big", "tiny"], "pax": [1000.0, 9.0], "trips": [500.0, 1.0]})
    raw = S.route_factors(r, total_boardings=50_000, lam=0.5, prior_trips=0)
    shrunk = S.route_factors(r, total_boardings=50_000, lam=0.5, prior_trips=20)
    # 便が 1 本しかない路線の極端な比率（9 人/便）は、事前の便数で平均（約 2 人/便）に寄る
    assert shrunk.loc["tiny"] > raw.loc["tiny"]


def test_rejects_bad_inputs():
    with pytest.raises(ValueError):
        S.route_factors(_routes(), total_boardings=10_000, lam=1.5)
    with pytest.raises(ValueError):
        S.route_factors(_routes(), total_boardings=0, lam=0.5)
    with pytest.raises(ValueError):
        S.route_factors(_routes().assign(trips=[0.0, 0.0]), total_boardings=10, lam=0.5)


def test_apply_scales_cells_by_route():
    cells = pd.DataFrame({"route_id": ["A", "B"], "sample_per_trip": [2.0, 2.0]})
    f = pd.Series({"A": 10.0, "B": 30.0})
    out = S.apply_factors(cells, f)
    np.testing.assert_allclose(out.load, [20.0, 60.0])
    np.testing.assert_allclose(out.factor, [10.0, 30.0])


def test_apply_uses_mean_factor_for_unknown_route():
    cells = pd.DataFrame({"route_id": ["Z"], "sample_per_trip": [1.0]})
    out = S.apply_factors(cells, pd.Series({"A": 10.0, "B": 30.0}))
    assert out.load.iloc[0] == pytest.approx(20.0)
