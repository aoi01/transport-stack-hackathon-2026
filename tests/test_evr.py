"""evr_*（既存バス路線の EV 化シミュレータ）のデータ作りの試験。作りものの町（tests/evr_fixture.py）で確かめる。"""
import datetime as dt
import json
import math

import numpy as np
import pandas as pd
import pytest

import evr_fixture as F
from tsh import evr_blocks as B
from tsh import evr_build
from tsh import evr_dem as DEM
from tsh import evr_gtfs as G
from tsh import evr_match as M
from tsh import evr_osm as O
from tsh.evr_geo import Proj, cumlen, decode_polyline, encode_polyline, haversine_m, resample, simplify


# ---------------------------------------------------------------- evr_geo

def test_polyline_roundtrip_and_known_value():
    # Google の説明にある例: (38.5, -120.2), (40.7, -120.95), (43.252, -126.453) → "_p~iF~ps|U_ulLnnqC_mqNvxq`@"
    lat, lon = [38.5, 40.7, 43.252], [-120.2, -120.95, -126.453]
    s = encode_polyline(lat, lon)
    assert s == "_p~iF~ps|U_ulLnnqC_mqNvxq`@"
    assert decode_polyline(s) == list(zip(lat, lon))


def test_proj_distance_matches_haversine_within_city_scale():
    p = Proj(139.6, 35.45)
    x, y = p.xy([139.6, 139.7], [35.45, 35.52])
    flat = math.hypot(x[1] - x[0], y[1] - y[0])
    assert flat == pytest.approx(float(haversine_m(139.6, 35.45, 139.7, 35.52)), rel=2e-3)
    lon, lat = p.ll(x, y)
    assert lon[1] == pytest.approx(139.7) and lat[1] == pytest.approx(35.52)


def test_resample_and_simplify_keep_ends():
    x, y = np.array([0.0, 100.0, 100.0]), np.array([0.0, 0.0, 50.0])
    rx, ry, s = resample(x, y, 15.0)
    assert s[-1] == pytest.approx(150.0) and (rx[0], ry[0]) == (0.0, 0.0) and (rx[-1], ry[-1]) == (100.0, 50.0)
    assert np.diff(s).max() <= 15.0 + 1e-9
    keep = simplify(np.array([0, 50, 100, 100.0]), np.array([0, 0.5, 0, 80.0]), 2.0)
    assert list(keep) == [0, 2, 3]


# ---------------------------------------------------------------- evr_gtfs

@pytest.fixture(scope="module")
def city(tmp_path_factory):
    root = tmp_path_factory.mktemp("evr")
    return F.make_city(root)


@pytest.fixture(scope="module")
def feed(city):
    return G.read_feed(city["gtfs"])


def test_service_days_pick_the_usual_timetables_not_the_public_holiday(feed):
    days = G.service_days(feed)
    assert days["weekday"]["services"] == ["WK"] and days["saturday"]["services"] == ["SAT"]
    assert days["holiday"]["services"] == ["SUN"]
    # 11/3（火）は祝日で休日ダイヤ。平日の代表日にはならない
    assert G.active_services(feed, dt.date(2026, 11, 3)) == frozenset({"SUN"})
    assert days["weekday"]["date"] == "20261104"


def test_day_trips_times_and_after_midnight(feed):
    wk = G.day_trips(feed, ["WK"])
    assert len(wk) == (97 + 49 + 16) * 2
    first = wk.iloc[0]
    assert first["dep"] == 360.0 and first["arr"] == pytest.approx(376.0)
    sun = G.day_trips(feed, ["SUN"])
    assert sun["dep"].max() == pytest.approx(1505.0)        # 25:05 発（下りは 5 分遅れ）


def test_patterns_and_lines_follow_the_shape(feed):
    trips, pats = G.add_patterns(G.day_trips(feed, ["WK"]))
    assert len(pats) == 6 and pats["trips"].sum() == len(trips)
    lines = G.pattern_lines(pats, feed, F.PROJ)
    km = {(p.route_id, p.headsign): ln["km"] for p, ln in zip(pats.itertuples(), lines)}
    assert km[("R1", "東団地")] == pytest.approx(4.0, abs=0.02)
    assert sorted(round(ln["km"], 1) for ln in lines) == [2.5, 2.5, 3.0, 3.0, 4.0, 4.0]
    assert {ln["source"] for ln in lines} == {"shape"}


def test_without_shapes_the_line_joins_the_stops(tmp_path):
    f = G.read_feed(F.make_gtfs(tmp_path / "g.zip", with_shapes=False))
    _, pats = G.add_patterns(G.day_trips(f, ["WK"]))
    lines = G.pattern_lines(pats, f, F.PROJ)
    assert {ln["source"] for ln in lines} == {"stops"}
    assert max(ln["km"] for ln in lines) == pytest.approx(4.0, abs=0.02)


def test_cut_shape_short_turn_and_loop():
    sx, sy = np.arange(0, 1001, 100.0), np.zeros(11)
    x, y, ok = G.cut_shape(sx, sy, (200.0, 5.0), (700.0, -5.0))
    assert ok and x[0] == 200.0 and x[-1] == 700.0
    # 循環: 始発と終着が同じ場所。全周を残す
    ang = np.linspace(0, 2 * np.pi, 41)
    lx, ly = 500 * np.cos(ang), 500 * np.sin(ang)
    x, y, ok = G.cut_shape(lx, ly, (500.0, 0.0), (500.0, 0.0))
    assert ok and len(x) == 41
    # 停留所が線から遠すぎるときは切らない
    assert G.cut_shape(sx, sy, (200.0, 400.0), (700.0, 0.0))[2] is False


def test_route_groups_use_route_number(feed):
    g = G.route_groups(feed)
    assert dict(zip(g["route_id"], g["name"])) == {"R1": "1", "R2": "2", "R3": "3"}


# ---------------------------------------------------------------- evr_osm

@pytest.mark.parametrize("v,exp", [("3.3", 3.3), ("3.3 m", 3.3), ("3,3m", 3.3), ("330 cm", 3.3), ("default", None),
                                   ("11'6\"", None), ("", None), (None, None)])
def test_parse_meters(v, exp):
    assert O.parse_meters(v) == exp


@pytest.mark.parametrize("v,exp", [("3.0m〜5.5m", (3.0, 5.5)), ("5.5m〜13.0m", (5.5, 13.0)), ("13.0m〜", (13.0, math.inf)),
                                   ("1.5m未満", (0.0, 1.5)), ("", None)])
def test_parse_yh_width(v, exp):
    assert O.parse_yh_width(v) == exp


def test_way_width_prefers_measured_then_class_then_lanes():
    assert O.way_width({"width": "6.2", "yh:WIDTH": "3.0m〜5.5m", "lanes": "2"}) == (6.2, 6.2, "width")
    assert O.way_width({"yh:WIDTH": "3.0m〜5.5m", "lanes": "2"}) == (3.0, 5.5, "yh")
    assert O.way_width({"lanes": "2"}) == (5.5, 7.0, "lanes")
    lo, hi, src = O.way_width({"highway": "residential"})
    assert math.isnan(lo) and src == ""
    assert O.parse_tonnes("14 t") == 14.0 and O.parse_tonnes("8000 kg") == 8.0
    assert O.is_oneway({"oneway": "yes"}) and O.is_oneway({"highway": "motorway"}) and not O.is_oneway({"oneway": "no"})
    assert O.is_motorroad({"highway": "trunk", "motorroad": "yes"}) and not O.is_motorroad({"highway": "trunk"})


def test_tile_boxes_cover_the_area_without_gaps():
    boxes = O.tile_boxes(35.30, 139.45, 35.61, 139.74, 0.05)
    assert len(boxes) == 7 * 6
    assert min(b[0] for b in boxes) == 35.30 and max(b[2] for b in boxes) == 35.61
    assert max(b[3] for b in boxes) == 139.74
    q = O.road_query(boxes[0])
    assert q.startswith("[out:json]") and "out tags geom;" in q and "(35.3,139.45,35.35,139.5)" in q


def test_graph_respects_oneway_and_measures_road_distance():
    ways = F.osm_ways()
    gr = O.Graph(ways, F.PROJ)
    a, e = (np.array([0.0]), np.array([0.0])), (np.array([0.0]), np.array([2500.0]))
    assert gr.distances(a, e)[0, 0] == pytest.approx(2500.0, abs=1.0)        # 丘の道は北行きの一方通行
    # 帰りは丘の道を使えないので、尾根道 → 団地通り → 駅前通りの遠回り
    back = gr.distances(e, a)[0, 0]
    assert back == pytest.approx(math.hypot(4000, 500) + 3000 + 4000, abs=2.0)


# ---------------------------------------------------------------- evr_match

@pytest.fixture(scope="module")
def roads():
    return O.Roads(F.osm_ways(), F.PROJ)


def _line(route):
    pts = np.array(F.LINES[route], float)
    return pts[:, 0], pts[:, 1]


def test_required_width_follows_vehicle_restriction_order_article_5():
    # 幅 2.485 m（エルガEV）: 対面通行は 2 × 2.485 + 0.5 = 5.47 m、一方通行は 2.985 m
    assert M.required_width(2.485, False) == pytest.approx(5.47)
    assert M.required_width(2.485, True) == pytest.approx(2.985)
    assert M.width_status(5.5, 7.0, 2.485, False) == "ok"
    assert M.width_status(3.0, 5.5, 2.485, False) == "check"
    assert M.width_status(3.0, 5.0, 2.485, False) == "ng"
    assert M.width_status(4.0, 4.0, 2.485, True) == "ok"
    assert M.width_status(math.nan, math.nan, 2.485, False) == "unknown"


def test_route_1_finds_the_narrow_class_but_not_the_crossing_height_limit(roads):
    c = M.checks(M.match_line(*_line("1"), roads), roads)
    assert c["matched"] > 0.98
    assert len(c["narrow"]) == 1
    start_km, length_m, lo, hi, one, src = c["narrow"][0][:6]
    assert start_km == pytest.approx(2.0, abs=0.03) and length_m == pytest.approx(400, abs=31)
    assert (lo, hi, one, src) == (3.0, 5.5, 0, "y")
    assert c["height"] == []                      # x=1000 の高さ制限 3.0 m は横切るだけの道
    assert c["motor_km"] == 0.0
    assert c["structure"].sum() * M.STEP == pytest.approx(200, abs=31)      # 橋の区間


def test_route_2_finds_height_limit_narrow_two_way_road_and_motorway(roads):
    c = M.checks(M.match_line(*_line("2"), roads), roads)
    assert [h[0] for h in c["height"]] == [3.2] and c["height"][0][3] == "線路下"
    assert c["motor_km"] == pytest.approx(0.6, abs=0.04) and c["motor_over60_km"] == pytest.approx(0.6, abs=0.04)
    # 幅 5.0 m の対面通行（y=0〜2000）は 1 つながりの区間になる
    assert len(c["narrow"]) == 1 and c["narrow"][0][1] == pytest.approx(2000, abs=31)
    assert c["narrow"][0][2:6] == [5.0, 5.0, 0, "w"]


def test_route_3_is_one_way(roads):
    c = M.checks(M.match_line(*_line("3"), roads), roads)
    assert c["oneway_km"] == pytest.approx(2.5, abs=0.05)
    assert c["narrow"] == []          # 一方通行で幅 4 m。幅 2.5 m の車でも 3.0 m あれば足りる


# ---------------------------------------------------------------- evr_dem

def test_decode_png_matches_gsi_rule():
    rgb = np.array([[[0, 0, 0], [0, 39, 16], [128, 0, 0], [255, 255, 156]]], np.uint8)
    h = DEM.decode_png(rgb)
    assert h[0, 0] == 0.0 and h[0, 1] == pytest.approx(100.0) and math.isnan(h[0, 2]) and h[0, 3] == pytest.approx(-1.0)
    assert (F.encode_dem(np.array([12.34, -5.0])) == np.array([[0, 4, 210], [255, 254, 12]])).all()


def test_climb_ignores_small_noise_and_bridge_is_levelled():
    z = np.array([10, 10.5, 10, 10.6, 10.2, 20, 19.5, 30, 5.0])
    up, down = DEM.climb(z, 2.0)
    assert up == pytest.approx(20.0) and down == pytest.approx(25.0)
    flat = DEM.bridge_over(np.array([10, 10, -5, -5, 10, 10.0]), np.array([0, 0, 1, 1, 0, 0], bool))
    assert flat.tolist() == [10, 10, 10, 10, 10, 10]
    assert DEM.fill_nan(np.array([np.nan, 1, np.nan, 3, np.nan])).tolist() == [1, 1, 2, 3, 3]
    assert DEM.max_grade(np.arange(0, 31, 1.5), 15.0, 90.0) == pytest.approx(0.1)


def test_dem_sample_reads_cached_tiles_offline(city):
    dem = DEM.Dem(city["cache"] + "/dem", online=False)
    lon, lat = F.PROJ.ll(np.array([0.0, 0.0, 3100.0]), np.array([0.0, 2000.0, 0.0]))
    z = dem.sample(lon, lat)
    assert z[0] == pytest.approx(10.0, abs=0.2) and z[1] == pytest.approx(50.0, abs=0.2)
    assert z[2] == pytest.approx(-5.0, abs=0.2)             # 橋の下の谷
    far = dem.sample(np.array([140.5]), np.array([36.5]))   # タイルの無い場所
    assert math.isnan(far[0]) and dem.stats["missing"] == 1


# ---------------------------------------------------------------- evr_blocks

def _trips(rows):
    return pd.DataFrame(rows, columns=["dep", "arr", "t_from", "t_to", "km", "pattern"])


def test_cluster_terminals_merges_nearby_stops_and_names_by_use():
    ids = ["a1", "a2", "b"]
    m, t = B.cluster_terminals(ids, np.array([0.0, 30.0, 4000.0]), np.array([0.0, 0.0, 0.0]),
                               np.array([10.0, 3.0, 50.0]), ["駅前", "駅前北口", "団地"])
    assert m == {"a1": 1, "a2": 1, "b": 0}
    assert t["name"].tolist() == ["団地", "駅前"] and t["x"].iloc[1] == pytest.approx(30 * 3 / 13)


def test_chain_shuttle_needs_five_vehicles_and_turns_at_the_terminal():
    rows = []
    for i in range(97):
        rows.append([360 + 10 * i, 376 + 10 * i, 0, 1, 4.0, 0])
        rows.append([365 + 10 * i, 381 + 10 * i, 1, 0, 4.0, 1])
    t = _trips(rows)
    km = np.array([[0.0, 4.0], [4.0, 0.0]])
    veh = B.chain(t, km, np.array([1.0, 5.0]), np.array([1.0, 5.0]))
    assert len(veh) == 5
    assert sorted(i for v in veh for i, _ in v) == list(range(len(t)))
    assert {how for v in veh for _, how in v[1:]} == {"same"}
    lg = B.legs(veh[0], t, km, np.array([1.0, 5.0]), np.array([1.0, 5.0]))
    assert lg[0][0] == B.PULL_OUT and lg[-1][0] == B.PULL_IN
    assert all(b[1] >= a[2] - 1e-9 for a, b in zip(lg, lg[1:]))            # 時刻が前後しない
    assert all(a[6] == b[5] for a, b in zip(lg, lg[1:]))                   # 着いた場所から次が出る


def test_peak_only_route_returns_to_depot_at_midday():
    rows = [[420 + 15 * i, 430 + 15 * i, 0, 1, 2.5, 0] for i in range(8)]
    rows += [[425 + 15 * i, 435 + 15 * i, 1, 0, 2.5, 1] for i in range(8)]
    rows += [[1020 + 15 * i, 1030 + 15 * i, 0, 1, 2.5, 0] for i in range(8)]
    rows += [[1025 + 15 * i, 1035 + 15 * i, 1, 0, 2.5, 1] for i in range(8)]
    t = _trips(rows)
    km = np.array([[0.0, 2.5], [2.5, 0.0]])
    out, inn = np.array([1.0, 3.0]), np.array([1.0, 3.0])
    veh = B.chain(t, km, out, inn)
    assert len(veh) == 3                                   # 1 往復 45 分・15 分おき → 3 台。朝の 3 台が夕方も走る
    hows = [how for v in veh for _, how in v]
    assert hows.count("depot") == 3 and hows.count("new") == 3
    s = B.summarize([B.legs(v, t, km, out, inn) for v in veh])
    assert s["depot_returns"].tolist() == [1, 1, 1]
    assert s["km"].sum() == pytest.approx(32 * 2.5 + s["deadhead_km"].sum())


def test_chain_deadheads_between_nearby_terminals_instead_of_new_vehicle():
    t = _trips([[360, 380, 0, 1, 5.0, 0], [400, 420, 2, 0, 5.0, 1]])
    km = np.array([[0, 5, 5.5], [5, 0, 1.5], [5.5, 1.5, 0.0]])
    veh = B.chain(t, km, None, None)
    assert len(veh) == 1 and veh[0][1] == (1, "dh")
    lg = B.legs(veh[0], t, km, None, None)
    assert [x[0] for x in lg] == [B.TRIP, B.DEADHEAD, B.TRIP] and lg[1][3] == 1.5
    far = B.chain(t, km, None, None, B.Params(max_deadhead_km=1.0))
    assert len(far) == 2


def test_block_ids_from_gtfs_are_used_as_is():
    t = _trips([[360, 380, 0, 1, 5.0, 0], [390, 410, 1, 0, 5.0, 1], [700, 720, 0, 1, 5.0, 0]])
    t["block_id"] = ["x", "x", "x"]
    out = np.array([1.0, 2.0])
    veh = B.chain_from_block_ids(t, out, out)
    assert veh == [[(0, "new"), (1, "same"), (2, "depot")]]


# ---------------------------------------------------------------- evr_build（通し）

@pytest.fixture(scope="module")
def built(city, tmp_path_factory):
    out = tmp_path_factory.mktemp("out")
    data = evr_build.build(city, online=False, out_dir=out / "data", results_dir=out / "results", log=lambda *_: None)
    return data, out


def test_build_writes_app_data_that_parses(built):
    data, out = built
    text = (out / "data" / "sample.js").read_text(encoding="utf-8")
    payload = json.loads(text[text.index("] = ") + 4:text.rindex(";")])
    assert payload["key"] == "sample" and len(payload["routes"]) == 3
    assert (out / "results" / "sample_routes.csv").exists()
    assert payload["days"]["weekday"]["trips"] == 324 and payload["days"]["holiday"]["trips"] == 82


def test_build_route_numbers_add_up(built):
    data, _ = built
    r1 = next(r for r in data["routes"] if r["name"] == "1")
    assert r1["trips"] == [194, 120, 82]
    assert r1["km"][0] == pytest.approx(194 * 4.0, rel=0.01)
    total = sum(r["km"][0] for r in data["routes"])
    assert data["days"]["weekday"]["km"] == pytest.approx(total, abs=1.0)
    assert data["annual_factor"] > 250


def test_build_slopes_and_road_checks_reach_the_app(built):
    data, _ = built
    by = {(data["routes"][p["r"]]["name"], p["h"], p["a"] == data["patterns"][0]["a"]): p for p in data["patterns"]}
    up3 = [p for p in data["patterns"] if data["routes"][p["r"]]["name"] == "3"]
    assert sorted((p["up"], p["dn"]) for p in up3) == [(0, pytest.approx(50, abs=3)), (pytest.approx(50, abs=3), 0)]
    r1 = [p for p in data["patterns"] if data["routes"][p["r"]]["name"] == "1"]
    assert all(p["up"] == 0 and p["dn"] == 0 for p in r1)          # 橋の下の谷は坂に数えない
    r2 = [p for p in data["patterns"] if data["routes"][p["r"]]["name"] == "2"]
    assert all([h[0] for h in p["ht"]] == [3.2] and p["mk"] > 0.5 for p in r2)
    assert all(len(p["prof"]) >= 20 and len(decode_polyline(p["line"])) >= 2 for p in data["patterns"])
    assert by and data["method"]["matched_share"] > 0.95


def test_build_blocks_cover_every_weekday_trip_once(built):
    data, _ = built
    trips = [lg for b in data["blocks"] for lg in b["l"] if lg[0] == B.TRIP]
    assert len(trips) == data["days"]["weekday"]["trips"]
    assert sum(lg[3] for lg in trips) == pytest.approx(data["days"]["weekday"]["km"], rel=0.01)
    for b in data["blocks"]:
        assert b["d"] == 0 and b["l"][0][0] == B.PULL_OUT and b["l"][-1][0] == B.PULL_IN
        assert all(y[1] >= x[2] - 0.11 for x, y in zip(b["l"], b["l"][1:]))
    assert 7 <= len(data["blocks"]) <= 14
    assert data["pois"]["chargers"][0][2] == "駅前充電所" and data["pois"]["substations"][0][3] == "66000"
