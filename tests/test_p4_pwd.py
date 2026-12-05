"""tsh.p4_pwd のテスト（PWD の道路台帳と KML の線を道路名で結ぶ）。"""
from __future__ import annotations

from tsh import p4_pwd as P

KML = """<kml><Document>
<Placemark id="a"><name>Ring Road</name><LineString><coordinates>77.1,28.6,0 77.2,28.6,0</coordinates></LineString></Placemark>
<Placemark><name>Aurobindo Marg</name><MultiGeometry><LineString><coordinates>77.0,28.5 77.01,28.51</coordinates>
</LineString></MultiGeometry></Placemark>
<Placemark><name>Point</name><Point><coordinates>77,28</coordinates></Point></Placemark>
</Document></kml>"""


def test_kml_lines_reads_linestrings_and_attributes():
    out = P.kml_lines(KML)
    assert [n for n, _ in out] == ["Ring Road", "Aurobindo Marg"]
    assert out[0][1] == [(77.1, 28.6), (77.2, 28.6)]


def test_norm_name():
    assert P.norm_name("Sri Aurobindo Marg") == P.norm_name("sri aurobindo road")


def test_match_exact_fuzzy_and_drops_conflicts():
    rows = [{"road_name": "Ring Road", "right_of_way_m": 45, "no_of_lanes": 8},
            {"road_name": "Sri Aurobindo Marg", "right_of_way_m": 30, "no_of_lanes": 6},
            {"road_name": "Link Road", "right_of_way_m": 18, "no_of_lanes": 2},
            {"road_name": "Link Road", "right_of_way_m": 24, "no_of_lanes": 4},     # 同名で ROW が違う → 使わない
            {"road_name": "Tiny Lane", "right_of_way_m": 0.22, "no_of_lanes": 2}]   # 入力の誤り → 使わない
    lines = [("Ring Road", [(0, 0), (1, 1)]), ("Sri Arobindo Marg", [(0, 0), (1, 1)]),
             ("Link Road", [(0, 0), (1, 1)]), ("Tiny Lane", [(0, 0), (1, 1)]), ("Unknown", [(0, 0), (1, 1)])]
    out = P.match(rows, lines)
    assert [(x["road_name"], x["match"]) for x in out] == [("Ring Road", "exact"), ("Sri Aurobindo Marg", "fuzzy")]
    assert out[0]["row_m"] == 45.0 and out[0]["lanes"] == 8
