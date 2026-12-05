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
