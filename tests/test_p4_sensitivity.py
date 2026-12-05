"""tsh.p4_sensitivity のテスト（データを使わない部分）。"""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from tsh import p4_fleet as F
from tsh import p4_plan as P
from tsh import p4_routes as R
from tsh import p4_schedule as S
from tsh import p4_sensitivity as SE


def test_variants_are_unique_and_known():
    names = [v.name for v in SE.VARIANTS]
    assert len(names) == len(set(names))
    assert SE.variant("baseline").param is None
    with pytest.raises(ValueError, match="zzz"):
        SE.variant("zzz")
    for v in SE.VARIANTS:
        if v.param:
            assert v.param in SE.BASE and v.value != SE.BASE[v.param]


@pytest.mark.parametrize("v, mod, name, want", [
    (SE.Variant("a", "feeder_share", 0.25), P, "FEEDER_SHARE", 0.25),
    (SE.Variant("c", "charger_kw", 60.0), S, "CHARGER_KW", 60.0),
    (SE.Variant("m", "max_copy", 0.5), P, "MAX_COPY", 0.5),
    (SE.Variant("f", "fleet", 400.0), P, "FLEET", 400),
    (SE.Variant("w", "walk_m", 300.0), R, "WALK_M", 300.0),
    (SE.Variant("b", "base_share", 0.8), P, "BASE_SHARE", 0.8),
])
def test_apply_patches_and_restores(v, mod, name, want):
    before = getattr(mod, name)
    with SE.apply(v):
        assert getattr(mod, name) == want
    assert getattr(mod, name) == before


def test_apply_restores_on_error():
    before = P.FLEET
    with pytest.raises(RuntimeError), SE.apply(SE.Variant("f", "fleet", 600.0)):
        raise RuntimeError("x")
    assert P.FLEET == before


def test_apply_unknown_param():
    with pytest.raises(ValueError), SE.apply(SE.Variant("x", "speed", 1.0)):
        pass


def test_range_patch_reaches_schedule_route():
    band = [S.Band("all", 0, 600, 1, 60.0)]
    orig = S.schedule_route
    base = S.schedule_route(20.0, band, 1, station_charge_min=0.0)
    with SE.apply(SE.Variant("r", "range_km", 120.0)):
        low = S.schedule_route(20.0, band, 1, station_charge_min=0.0)
        assert F.RANGE_KM == 120.0
    assert S.schedule_route is orig
    # 10 周 × 20 km = 200 km: どちらの航続距離でも足りず、残りの差は航続距離の差と同じ
    assert low.min_km_left == pytest.approx(base.min_km_left + (120.0 - F.RANGE_KM))


def test_walk_patch_changes_covered_radius():
    pop = pd.DataFrame({"x": [0.0, 350.0, 450.0], "y": [0.0, 0.0, 0.0]})
    stops = np.array([[0.0, 0.0]])
    assert R.covered(pop, stops).tolist() == [True, True, False]
    with SE.apply(SE.Variant("w", "walk_m", 300.0)):
        assert R.covered(pop, stops).tolist() == [True, False, False]
    with SE.apply(SE.Variant("w", "walk_m", 500.0)):
        assert R.covered(pop, stops).tolist() == [True, True, True]


def test_served_flags():
    pop_xy = np.array([[0.0, 0.0], [299.0, 0.0], [301.0, 0.0]])
    assert SE.served_flags(pop_xy, np.array([[0.0, 0.0]]), 300.0).tolist() == [True, True, False]


def test_in_area():
    from shapely.geometry import box
    xy = np.array([[0.5, 0.5], [2.0, 0.5]])
    assert SE.in_area(xy, box(0, 0, 1, 1)).tolist() == [True, False]


def test_cover_mask_uses_walk_radius():
    class _C:
        pop = pd.DataFrame({"x": [0.0, 350.0, 450.0], "y": [0.0, 0.0, 0.0]})
    net = {"plans": [{"routes": [{"stops": np.array([[0.0, 0.0]])}]}, {"routes": []}]}
    assert SE.cover_mask(_C(), net).tolist() == [True, True, False]
    with SE.apply(SE.Variant("w", "walk_m", 300.0)):
        assert SE.cover_mask(_C(), net).tolist() == [True, False, False]


def test_compare_routes():
    base = {"A": {"sig": "s1", "buses": 3}, "B": {"sig": "s2", "buses": 2}}
    assert SE.compare_routes(base, base) == {"same_routes_as_baseline": True, "routes_kept_from_baseline_%": 100.0,
                                             "same_buses_per_route": True}
    moved = {"A": {"sig": "s1", "buses": 4}, "B": {"sig": "s2", "buses": 2}}
    assert SE.compare_routes(base, moved)["same_buses_per_route"] is False
    half = {"A": {"sig": "s1", "buses": 3}, "C": {"sig": "s3", "buses": 2}}
    out = SE.compare_routes(base, half)
    assert out["routes_kept_from_baseline_%"] == 50.0 and not out["same_routes_as_baseline"]


def _run(name, newly, wait, routes):
    row = {c: 0 for c in SE.COLUMNS}
    return row | {"variant": name, "param": "-", "value": None, "people_newly_served": newly,
                  "mean_wait_min": wait, "routes_detail": routes}


def test_table_adds_deltas_in_variant_order():
    r = {"A": {"sig": "s1", "buses": 3}}
    df = SE.table([_run("fleet_400", 900, 5.0, r), _run("baseline", 1000, 4.0, r)])
    assert df.variant.tolist() == ["baseline", "fleet_400"]
    assert df["newly_served_vs_baseline_%"].tolist() == [0.0, -10.0]
    assert df["wait_vs_baseline_%"].tolist() == [0.0, 25.0]
    assert list(df.columns) == SE.COLUMNS
    with pytest.raises(ValueError, match="baseline"):
        SE.table([_run("fleet_400", 900, 5.0, r)])
