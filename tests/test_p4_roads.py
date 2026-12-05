"""tsh.p4_roads のテスト（フィーダーバスが使ってよい道の判定）。

判定（上が優先）:
  1. Papli の実測が十分ある道 → 実測の中央値が片側 6 m（19.7 ft）以上なら可、未満なら不可
  2. 実測が無く、今のバスが走っている道（GTFS の路線か、バスの GPS）→ 可
  3. PWD の台帳で広い道（車線 4 以上、車線が無ければ ROW 24 m 以上）→ 可。PWD で狭い道は 4. に任せる
  4. どれも無い → OSM の幹線（trunk / primary / secondary とそのランプ）か、車線 4 以上なら可
衛星画像で確かめたあとの規則（strict）: 住宅地などの細い道は GPS だけでは可にしない、三次の道の PWD は
ROW 30 m・6 車線以上だけ、バスの GPS が 1 台も通らない secondary は幹線とみなさない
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
    ({"highway": "secondary"}, False, "osm_minor"),            # バスの GPS が無い secondary は不可
    ({"highway": "secondary", "bus_gps_vehicles": 1}, True, "osm_major"),
    ({"highway": "primary_link"}, True, "osm_major"),
    ({"highway": "tertiary", "lanes": "4"}, True, "osm_lanes"),
    ({"highway": "tertiary", "lanes": "2"}, False, "osm_minor"),
    ({"highway": "residential"}, False, "osm_minor"),
    ({"bus_gps": True, "highway": "tertiary"}, True, "bus_gps"),
    ({"bus_gps": True}, False, "osm_minor"),                   # 住宅地の道は GPS だけでは可にしない
    ({"bus_gps": True, "bus": True}, True, "bus_route"),
    ({"pwd_row_m": 30.0, "pwd_lanes": 6, "highway": "tertiary"}, True, "pwd"),
    ({"pwd_row_m": 30.0, "pwd_lanes": 2, "highway": "secondary", "bus_gps_vehicles": 1},
     True, "osm_major"),  # PWD で狭くても不可にしない
    ({"pwd_row_m": 18.0, "pwd_lanes": np.nan, "highway": "tertiary"}, False, "osm_minor"),  # 車線が無ければ ROW
    ({"pwd_row_m": 24.0, "pwd_lanes": 0, "highway": "secondary"}, True, "pwd"),
    ({"pwd_row_m": 24.0, "pwd_lanes": 4, "highway": "tertiary"}, False, "osm_minor"),  # 三次は 30 m・6 車線
    ({"pwd_row_m": 30.0, "pwd_lanes": 2, "bus_gps": True, "highway": "tertiary"}, True, "bus_gps"),  # バス優先
    ({"pwd_row_m": 30.0, "pwd_lanes": 6, "highway": "service"}, False, "osm_minor"),  # 並行する側道には PWD を使わない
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


def test_strict_false_keeps_rules_before_satellite_check():
    assert R.classify(_edges(highway="secondary"), strict=False).iloc[0].eligible
    assert R.classify(_edges(bus_gps=True), strict=False).iloc[0].reason == "bus_gps"
    e = _edges(highway="tertiary", pwd_row_m=24.0, pwd_lanes=4)
    assert R.classify(e, strict=False).iloc[0].eligible and not R.classify(e).iloc[0].eligible


def test_classify_legacy_ignores_pwd_and_gps():
    e = _edges(highway="tertiary", pwd_row_m=30.0, pwd_lanes=6, bus_gps=False)
    assert R.classify(e).iloc[0].eligible
    assert not R.classify_legacy(e).iloc[0].eligible


def test_evaluate_scores_each_source_against_measured():
    e = pd.DataFrame({
        "highway": ["primary", "tertiary", "tertiary", "residential"],
        "lanes": np.nan, "papli_ft": [25.0, 25.0, 12.0, 12.0], "papli_n": 5,
        "bus": False, "bus_gps": False,
        "pwd_row_m": [np.nan, 30.0, 18.0, np.nan], "pwd_lanes": [np.nan, 6, np.nan, np.nan], "length": 1000.0})
    out = R.evaluate(e)
    assert out["measured_km"] == 4.0 and out["measured_wide_%"] == 50.0
    assert out["all_new"]["accuracy_%"] == 100.0           # PWD が 2 本目の tertiary を可にする
    assert out["all_legacy"]["accuracy_%"] == 75.0         # 前の判定は 2 本目を誤って不可にする
    assert out["by_source"]["pwd"]["accuracy_%"] == 100.0


def test_pwd_per_edge_matches_parallel_line_not_crossing():
    import geopandas as gpd
    from shapely.geometry import LineString
    edges = gpd.GeoDataFrame(geometry=[LineString([(0, 0), (100, 0)]), LineString([(50, -50), (50, 50)]),
                                       LineString([(0, 200), (100, 200)])], crs="EPSG:32643")
    pwd = gpd.GeoDataFrame({"row_m": [30.0], "lanes": [6]}, geometry=[LineString([(-50, 5), (150, 5)])],
                           crs="EPSG:32643")
    out = R.pwd_per_edge(edges, pwd)
    assert out.pwd_row_m.iloc[0] == 30.0 and out.pwd_lanes.iloc[0] == 6
    assert np.isnan(out.pwd_row_m.iloc[1])   # 交差する道（向きが 90 度違う）には当てない
    assert np.isnan(out.pwd_row_m.iloc[2])   # 遠い道には当てない


# ---------- 実験: 一方通行は片方向分の幅でよい（classify(oneway_half=True)、docs/p4_oneway_experiment.md） ----------

@pytest.mark.parametrize("cols, ok_default, ok_half, reason_half", [
    # OSM の一方通行の車線（その向きの数）は 2 以上でよい
    ({"highway": "tertiary", "lanes": "2", "oneway": True}, False, True, "osm_lanes"),
    ({"highway": "residential", "lanes": "2", "oneway": True}, False, True, "osm_lanes"),
    ({"highway": "tertiary", "lanes": "1", "oneway": True}, False, False, "osm_minor"),
    # 両方向の道は今までどおり 4 車線
    ({"highway": "tertiary", "lanes": "2", "oneway": False}, False, False, "osm_minor"),
    ({"highway": "tertiary", "lanes": "2"}, False, False, "osm_minor"),           # oneway の列が無い = 両方向
    # 根拠の無い一方通行の細い道は広げない
    ({"highway": "residential", "oneway": True}, False, False, "osm_minor"),
    ({"highway": "tertiary", "oneway": True}, False, False, "osm_minor"),
    # PWD: 一方通行は ROW 12 m / 車線 2 でよい（三次・分類なしは今までどおり 30 m・6 車線、側道には使わない）
    ({"highway": "secondary", "pwd_row_m": 14.0, "pwd_lanes": np.nan, "oneway": True}, False, True, "pwd"),
    ({"highway": "secondary", "pwd_row_m": 30.0, "pwd_lanes": 2, "oneway": True}, False, True, "pwd"),
    ({"highway": "secondary", "pwd_row_m": 14.0, "pwd_lanes": np.nan, "oneway": False}, False, False, "osm_minor"),
    ({"highway": "tertiary", "pwd_row_m": 24.0, "pwd_lanes": 4, "oneway": True}, False, False, "osm_minor"),
    ({"highway": "residential", "pwd_row_m": 30.0, "pwd_lanes": 6, "oneway": True}, False, False, "osm_minor"),
    # Papli の実測（走った側の幅）は一方通行でも 6 m のまま
    ({"papli_ft": 15.0, "papli_n": 5, "lanes": "2", "oneway": True}, False, False, "measured"),
    ({"papli_ft": 21.0, "papli_n": 5, "oneway": True}, True, True, "measured"),
    # GPS_SKIP は変えない: 住宅地の一方通行は GPS だけでは可にしない
    ({"bus_gps": True, "oneway": True}, False, False, "osm_minor"),
    # OSM の oneway は文字列やリストのこともある（すべて True のときだけ一方通行）
    ({"highway": "tertiary", "lanes": "2", "oneway": "True"}, False, True, "osm_lanes"),
    ({"highway": "tertiary", "lanes": "2", "oneway": "[True, False]"}, False, False, "osm_minor"),
])
def test_classify_oneway_half(cols, ok_default, ok_half, reason_half):
    e = _edges(**cols)
    assert bool(R.classify(e).iloc[0].eligible) is ok_default          # 既定（オフ）は変わらない
    out = R.classify(e, oneway_half=True).iloc[0]
    assert bool(out.eligible) is ok_half
    assert out.reason == reason_half


def test_classify_oneway_half_off_by_default_matches_old_rule():
    # oneway の列があっても、既定では判定が変わらない
    rng = np.random.default_rng(0)
    n = 200
    e = pd.DataFrame({"highway": rng.choice(["residential", "tertiary", "secondary", "primary"], n),
                      "lanes": rng.choice(["1", "2", "3", "4", None], n),
                      "papli_ft": np.nan, "papli_n": 0, "bus": False,
                      "pwd_row_m": rng.choice([np.nan, 12.0, 18.0, 24.0, 30.0], n),
                      "pwd_lanes": rng.choice([np.nan, 2, 4, 6], n)})
    base = R.classify(e)
    with_col = R.classify(e.assign(oneway=rng.random(n) < 0.5))
    assert (base.eligible == with_col.eligible).all() and (base.reason == with_col.reason).all()
    half = R.classify(e.assign(oneway=False), oneway_half=True)
    assert (base.eligible == half.eligible).all()


def test_pwd_ok_per_edge_thresholds():
    ok = R.pwd_ok([14.0, 14.0, np.nan], [np.nan, np.nan, 2], min_lanes=[4, 2, 2], min_row_m=[24.0, 12.0, 12.0])
    assert ok.tolist() == [False, True, True]
    assert R.pwd_ok([24.0], [np.nan]).tolist() == [True]                # 既定は 24 m / 4 車線


# ---------- 判定の直し: 中央分離帯のある道の片側は OSM の車線 2 以上（classify(divided_pair_lanes=True)） ----------

def _lines(specs):
    import geopandas as gpd
    from shapely.geometry import LineString
    rows = [{"oneway": s.get("oneway", True), "name": s.get("name"), "junction": s.get("junction")} for s in specs]
    return gpd.GeoDataFrame(rows, geometry=[LineString(s["xy"]) for s in specs])


def test_divided_pairs_same_name_opposite_parallel():
    e = _lines([{"xy": [(0, 0), (200, 0)], "name": "Niti Marg"},
                {"xy": [(200, 20), (0, 20)], "name": "Niti Marg"}])
    assert R.divided_pairs(e).tolist() == [True, True]


def test_divided_pairs_both_unnamed_ok_but_different_names_not():
    e = _lines([{"xy": [(0, 0), (200, 0)]}, {"xy": [(200, 20), (0, 20)]}])
    assert R.divided_pairs(e).tolist() == [True, True]
    e = _lines([{"xy": [(0, 0), (200, 0)], "name": "A Marg"}, {"xy": [(200, 20), (0, 20)], "name": "B Marg"}])
    assert R.divided_pairs(e).tolist() == [False, False]          # 一方通行の対の別の通り
    e = _lines([{"xy": [(0, 0), (200, 0)], "name": "A Marg"}, {"xy": [(200, 20), (0, 20)]}])
    assert R.divided_pairs(e).tolist() == [False, False]          # 片方だけ名前なし


def test_divided_pairs_list_names_match_any():
    e = _lines([{"xy": [(0, 0), (200, 0)], "name": "['A Marg', 'B Road']"},
                {"xy": [(200, 20), (0, 20)], "name": "b road"}])
    assert R.divided_pairs(e).tolist() == [True, True]


def test_divided_pairs_rejects_same_direction_far_twoway_roundabout_and_t_junction():
    same_dir = _lines([{"xy": [(0, 0), (200, 0)]}, {"xy": [(0, 20), (200, 20)]}])
    assert not R.divided_pairs(same_dir).any()
    far = _lines([{"xy": [(0, 0), (200, 0)]}, {"xy": [(200, 60), (0, 60)]}])
    assert not R.divided_pairs(far).any()
    twoway = _lines([{"xy": [(0, 0), (200, 0)]}, {"xy": [(200, 20), (0, 20)], "oneway": False}])
    assert not R.divided_pairs(twoway).any()
    rb = _lines([{"xy": [(0, 0), (30, 0)], "junction": "roundabout"},
                 {"xy": [(30, 20), (0, 20)], "junction": "roundabout"}])
    assert not R.divided_pairs(rb).any()
    # 相手のいちばん近い所が相手の端（つながる・ずれて終わるだけ）なら並んでいるとみなさない
    ends = _lines([{"xy": [(0, 0), (200, 0)]}, {"xy": [(100, 15), (-100, 15)]}])
    assert R.divided_pairs(ends).tolist() == [False, False]


def test_divided_pairs_uses_local_direction_on_curved_partner():
    e = _lines([{"xy": [(0, 0), (100, 0)]},
                {"xy": [(300, 300), (300, 20), (0, 20)]}])            # 曲がった長い相手、近い所は逆向き
    assert R.divided_pairs(e).tolist()[0] is True


@pytest.mark.parametrize("cols, ok", [
    ({"highway": "tertiary", "lanes": "2", "oneway": True, "divided_pair": True}, True),
    ({"highway": "tertiary", "lanes": "2", "oneway": True, "divided_pair": False}, False),   # 分離帯の無い一方通行
    ({"highway": "tertiary", "lanes": "1", "oneway": True, "divided_pair": True}, False),
    ({"highway": "tertiary", "oneway": True, "divided_pair": True}, False),                  # 車線の根拠なし
    ({"highway": "secondary", "pwd_row_m": 14.0, "oneway": True, "divided_pair": True}, False),  # PWD は緩めない
    ({"papli_ft": 15.0, "papli_n": 5, "lanes": "3", "oneway": True, "divided_pair": True}, False),  # 実測が優先
    ({"highway": "tertiary", "lanes": "2", "oneway": False, "divided_pair": True}, False),
])
def test_classify_divided_pair_lanes(cols, ok):
    e = _edges(**cols)
    assert not R.classify(e).iloc[0].eligible or cols.get("papli_n")       # 既定（オフ）は今まで通り
    assert bool(R.classify(e, divided_pair_lanes=True).iloc[0].eligible) is ok
