"""tsh.p4_oneway のテスト（一方通行は片方向分の幅でよいとする実験）。"""
from __future__ import annotations

import geopandas as gpd
import numpy as np
import pandas as pd
import pytest
from shapely.geometry import LineString

from tsh import p4_oneway as OW


GRAPHML = """<?xml version='1.0' encoding='utf-8'?>
<graphml xmlns="http://graphml.graphdrawing.org/xmlns">
  <key id="d14" for="edge" attr.name="oneway" attr.type="string" />
  <key id="d12" for="edge" attr.name="highway" attr.type="string" />
  <graph edgedefault="directed">
    <node id="1"><data key="d12">x</data></node>
    <edge source="1" target="2" id="0"><data key="d12">tertiary</data><data key="d14">True</data></edge>
    <edge source="2" target="1" id="1"><data key="d14">False</data></edge>
    <edge source="2" target="3" id="0"><data key="d12">residential</data></edge>
  </graph>
</graphml>
"""


def test_oneway_flags_reads_graphml(tmp_path):
    p = tmp_path / "g.graphml"
    p.write_text(GRAPHML, encoding="utf-8")
    df = OW.oneway_flags(p)
    assert df[["u", "v", "key"]].values.tolist() == [[1, 2, 0], [2, 1, 1], [2, 3, 0]]
    assert df.oneway.tolist() == [True, False, False]


def _roads(**over) -> pd.DataFrame:
    base = {"highway": ["tertiary", "tertiary", "residential"], "lanes": ["2", "2", None],
            "papli_ft": np.nan, "papli_n": 0, "bus": False, "oneway": [True, False, True]}
    base.update(over)
    df = pd.DataFrame(base)
    return df.assign(eligible=False)


def test_reclassify_keeps_base_and_adds_oneway_half():
    out = OW.reclassify(_roads())
    assert out.eligible_base.tolist() == [False, False, False]
    assert out.eligible.tolist() == [True, False, False]       # 一方通行・2 車線だけ増える
    assert out.reason.tolist() == ["osm_lanes", "osm_minor", "osm_minor"]


def test_reclassify_refuses_when_base_does_not_match():
    with pytest.raises(RuntimeError):
        OW.reclassify(_roads().assign(eligible=True))


def test_opposite_partner_finds_parallel_reverse_oneway():
    geoms = [LineString([(0, 0), (100, 0)]),        # 東向き
             LineString([(100, 20), (0, 20)]),      # 20 m 北を西向き → 対
             LineString([(0, 200), (100, 200)]),    # 遠い
             LineString([(0, -10), (100, -10)])]    # 近いが同じ向き → 対ではない
    e = gpd.GeoDataFrame({"u": [1, 3, 5, 7], "v": [2, 4, 6, 8]}, geometry=geoms)
    got = OW.opposite_partner(e, np.array([0, 2]), np.array([0, 1, 2, 3]))
    assert got.tolist() == [True, False]
    # 同じ向きの道しか近くに無ければ対ではない
    assert OW.opposite_partner(e, np.array([3]), np.array([0, 2, 3])).tolist() == [False]


def test_main_refuses_production_results(tmp_path):
    with pytest.raises(SystemExit):
        OW.main(["plan", "--results-out", str(OW.C.RESULTS / "p4")])


def test_build_roads_refuses_production_data_dir(tmp_path, monkeypatch):
    def boom():
        raise AssertionError("何も読む前に止まるはず")
    monkeypatch.setattr(OW, "oneway_flags", boom)
    with pytest.raises(RuntimeError, match="本番"):
        OW.build_roads(OW.BASE_ROADS.parent, tmp_path)


def test_reclassify_divided_variant_only_relaxes_divided_pairs():
    geoms = [LineString([(0, 0), (200, 0)]), LineString([(200, 20), (0, 20)]),     # 分離帯の上下線（名前なし）
             LineString([(0, 500), (200, 500)])]                                     # 分離帯の無い一方通行
    e = gpd.GeoDataFrame({"highway": "tertiary", "lanes": "2", "papli_ft": np.nan, "papli_n": 0, "bus": False,
                          "oneway": True, "name": None, "junction": None, "eligible": False}, index=range(3),
                         geometry=geoms)
    out = OW.reclassify(e)
    assert out.divided_pair.tolist() == [True, True, False]
    assert out.eligible_divided.tolist() == [True, True, False]
    assert out.eligible.tolist() == [True, True, True]            # 一方通行すべての版
    v = OW.as_variant(out, "divided")
    assert v.eligible.tolist() == [True, True, False] and v.eligible_all.tolist() == [True, True, True]
    assert OW.pair_examples(v.assign(length=200.0))[0]["km"] == 0.4


def test_oneway_flags_reads_name_and_junction(tmp_path):
    xml = GRAPHML.replace('<key id="d12"', '<key id="d13" for="edge" attr.name="name" attr.type="string" />\n'
                          '  <key id="d12"').replace('<data key="d12">tertiary</data>',
                                                     '<data key="d13">Niti Marg</data>')
    p = tmp_path / "g.graphml"
    p.write_text(xml, encoding="utf-8")
    df = OW.oneway_flags(p)
    assert df.name.tolist()[0] == "Niti Marg" and df.junction.isna().all()
