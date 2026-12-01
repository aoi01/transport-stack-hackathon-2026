"""tsh.p4_roads のテスト（フィーダーバスが使ってよい道の判定）。

判定（上が優先）:
  1. Papli の実測が十分ある道 → 実測の中央値が片側 6 m（19.7 ft）以上なら可、未満なら不可
  2. 実測が無く、今のバスが走っている道 → 可
  3. どちらも無い → OSM の幹線（trunk / primary / secondary とそのランプ）か、車線 4 以上なら可
"""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from tsh import p4_roads as R


def _edges(**cols) -> pd.DataFrame:
    base = {"highway": "residential", "lanes": np.nan, "papli_ft": np.nan, "papli_n": 0, "bus": False}
    base.update(cols)
    return pd.DataFrame([base])


@pytest.mark.parametrize("cols, ok, reason", [
    ({"papli_ft": 24.0, "papli_n": 5}, True, "measured"),
    ({"papli_ft": 15.0, "papli_n": 5, "highway": "secondary", "bus": True}, False, "measured"),  # 実測が最優先
    ({"papli_ft": 24.0, "papli_n": 1}, False, "osm_minor"),          # 実測が少なすぎると使わない
    ({"bus": True}, True, "bus_route"),
    ({"highway": "secondary"}, True, "osm_major"),
    ({"highway": "primary_link"}, True, "osm_major"),
    ({"highway": "tertiary", "lanes": "4"}, True, "osm_lanes"),
    ({"highway": "tertiary", "lanes": "2"}, False, "osm_minor"),
    ({"highway": "residential"}, False, "osm_minor"),
])
def test_classify(cols, ok, reason):
    out = R.classify(_edges(**cols)).iloc[0]
    assert bool(out.eligible) is ok
    assert out.reason == reason


def test_classify_handles_list_tags_from_osm():
    # OSM の簡略化した道は highway や lanes が ['secondary', 'tertiary'] のようなリストになる
    e = _edges(highway="['secondary', 'tertiary']", lanes="['2', '4']")
    out = R.classify(e).iloc[0]
    assert out.eligible and out.reason == "osm_major"
    e = _edges(highway="['tertiary', 'residential']", lanes="['4', '6']")
    assert R.classify(e).iloc[0].reason == "osm_lanes"


def test_papli_per_edge_median_and_count():
    pts = pd.DataFrame({"edge": [0, 0, 0, 1], "width_ft": [20.0, 24.0, 22.0, 10.0], "dist_m": [3, 4, 30, 2]})
    out = R.papli_per_edge(pts, max_dist_m=15)
    assert out.loc[0, "papli_ft"] == pytest.approx(22.0) and out.loc[0, "papli_n"] == 2   # 30 m 離れた点は使わない
    assert out.loc[1, "papli_ft"] == pytest.approx(10.0) and out.loc[1, "papli_n"] == 1


def test_parse_papli_coordinates_from_image_url():
    df = pd.DataFrame({
        "lat": [1.0], "long": [2.0], "road_width_ft": [21.5],
        "image_url": ["https://app.paplilabs.com/image/28.6305504/77.2145538/e59f532d"]})
    out = R.papli_points(df)
    assert out.lat.iloc[0] == pytest.approx(28.6305504) and out.lon.iloc[0] == pytest.approx(77.2145538)
    assert out.width_ft.iloc[0] == 21.5
