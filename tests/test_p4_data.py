"""tsh.p4_data のテスト（向きを持つ道の網。ファイルを読まない部分）。"""
from __future__ import annotations

import networkx as nx
import pandas as pd

from tsh import p4_data as D


def test_directed_edges_keep_legal_reverse_of_eligible_roads():
    # 1 ⇄ 2: 両方向の道（1 → 2 だけ使ってよいと判定）。2 → 3: 一方通行。3 ⇄ 4: 狭い道
    e = pd.DataFrame({"u": [1, 2, 2, 3, 4], "v": [2, 1, 3, 4, 3],
                      "eligible": [True, False, True, False, False]})
    d = D.directed_edges(e)
    assert sorted(zip(d.u, d.v, strict=True)) == [(1, 2), (2, 1), (2, 3)]
    assert dict(zip(zip(d.u, d.v, strict=True), d.elig, strict=True)) == {(1, 2): True, (2, 1): False, (2, 3): True}


def test_undirected_rebuilds_previous_graph_from_eligible_edges():
    dg = nx.DiGraph()
    dg.add_edge(1, 2, length=100.0, bus=False, routes={"A"}, elig=True)
    dg.add_edge(2, 1, length=90.0, bus=True, routes={"B"}, elig=False)
    dg.add_edge(2, 3, length=50.0, bus=False, routes=set(), elig=True)
    g = D.undirected(dg)
    assert set(map(frozenset, g.edges)) == {frozenset({1, 2}), frozenset({2, 3})}
    assert g[1][2]["length"] == 100.0 and g[1][2]["routes"] == {"A"}


def test_depot_stops_exclude_metro_depots_and_crossings():
    s = pd.DataFrame({"stop_name": ["Rohini Depot 3", "Shastri Park Metro Depot", "Rani Khera Depot Crossing",
                                    "Kalkaji Depot", "Lajpat Nagar"]})
    assert D.depot_stops(s).stop_name.tolist() == ["Rohini Depot 3", "Kalkaji Depot"]


def test_load_roads_switches_between_oneway_6m_and_base(tmp_path, monkeypatch):
    import geopandas as gpd
    from shapely.geometry import LineString
    e = gpd.GeoDataFrame({"u": [1, 2], "v": [2, 3], "eligible": [True, True], "eligible_base": [True, False],
                          "reason": ["lanes", "lanes"], "reason_base": ["lanes", "narrow"]},
                         geometry=[LineString([(0, 0), (1, 0)]), LineString([(1, 0), (2, 0)])], crs="EPSG:32643")
    p = tmp_path / "roads.parquet"
    e.to_parquet(p)
    monkeypatch.setattr(D, "ROADS_ONEWAY", p)
    assert D.load_roads().eligible.tolist() == [True, True]
    base = D.load_roads(oneway_6m=False)
    assert base.eligible.tolist() == [True, False]
    assert base.reason.tolist() == ["lanes", "narrow"]


def test_load_roads_requires_built_table(tmp_path, monkeypatch):
    import pytest
    monkeypatch.setattr(D, "ROADS_ONEWAY", tmp_path / "missing.parquet")
    with pytest.raises(FileNotFoundError):
        D.load_roads()
