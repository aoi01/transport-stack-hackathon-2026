"""日本版（横浜市）駅フィーダー EV バスの部品のテスト（データ不要の純粋な関数だけ）。"""
import numpy as np
import pandas as pd
import pytest

from tsh import jp_access as A
from tsh import jp_data as D
from tsh import jp_demand as DM
from tsh import jp_ops as O
from tsh import jp_plan as P
from tsh import p4_schedule as SCH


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


def _ops(c, r, depot_km, v=None):
    v = v or O.MIDSIZE
    c.drive_kwh = {k: c.cycle_km * v.kwh_per_km for k in O.SEASONS}
    P.operations(c, r, depot_km=depot_km, v=v)


def test_operations_battery_and_buses():
    r = P.Rules()
    c = _cand()
    _ops(c, r, 4.0)
    assert c.battery_ok
    assert c.buses == int(np.ceil(c.cycle_min / r.headway_min))
    assert c.layover_min >= r.layover_min
    assert c.deficit_kwh <= O.MIDSIZE.battery_kwh * (1 - r.soc_floor) * r.battery_margin
    assert c.worst_season == "冬"                 # 冬の暖房がいちばん重い（仮定の補機の電力）
    # 長い路線は折返しの充電を延ばす
    long_c = _cand(cycle_km=14.0, run_min=60.0)
    _ops(long_c, r, 4.0)
    assert long_c.layover_min > c.layover_min


def test_operations_infeasible_battery():
    r = P.Rules(charger_kw=1.0, max_layover_min=8.0)
    c = _cand(cycle_km=10.0, run_min=30.0)
    _ops(c, r, 10.0)
    assert not c.battery_ok
    assert not P.checks(c, r)["電池（1日の不足・見積もり）"]["ok"]


def test_checks_limits():
    r = P.Rules()
    c = _cand()
    _ops(c, r, 2.0)
    ck = P.checks(c, r)
    assert all(v["ok"] for v in ck.values())
    c.out_km = 5.5
    assert not P.checks(c, r)["道のり"]["ok"]
    loop = _cand(kind="循環", cycle_km=9.5)
    _ops(loop, r, 2.0)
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
        c.cover = {"flat": (np.array(cov), np.zeros(len(cov)), np.zeros(len(cov))),
                   "slope": (np.array(cov), np.zeros(len(cov)), np.zeros(len(cov)))}
        cands.append(c)
    out = P.solve(cands, w, "flat", 300, budget=3, rules=r)
    # 駅 0 は 1 本まで（充電器 1 基）。予算 3 台: 候補 0（2 台, 90 人）+ 候補 1（1 台, +30 人）= 120 人
    assert sorted(out["chosen"]) == [0, 1]
    assert out["covered"] == pytest.approx(120.0)
    assert out["gap"] == pytest.approx(0.0, abs=1e-6)
    assert out["buses_used"] <= 3


def test_solve_riders_objective_and_epsilon():
    """利用者の目的: 同じ節点は 1 回だけ数える。ε 制約でカバーの下限を付けると、カバーの多い案に戻る。"""
    r = P.Rules()
    w = np.array([0.0, 100.0, 100.0, 5.0, 0.0])
    cands = []
    # 候補 0: 遠い人を多くカバーするが利用者は少ない。候補 1・2: カバーは少ないが利用者が多い（同じ節点 3 を共有）
    for i, (cov, ride, val) in enumerate([([1, 2], [1], [1.0]), ([3], [3], [50.0]), ([4], [3, 4], [50.0, 30.0])]):
        c = _cand()
        c.cid, c.station, c.buses, c.chargers = i, i, 1, 1
        z = np.zeros(len(cov))
        c.cover = {"flat": (np.array(cov), z, z), "slope": (np.array(cov), z, z)}
        c.riders[("flat", "mid")] = {"nodes": np.array(ride), "shift": np.array(val), "induced": np.zeros(len(ride))}
        cands.append(c)
    best_ride = P.solve(cands, w, "flat", 300, budget=2, rules=r, ride_key=("flat", "mid"), objective="ride")
    # {0,2} = 1 + 50 + 30 = 81、{1,2} = 50 + 30 = 80（節点 3 は 1 回だけ。2 回数えると 130）、{0,1} = 51
    assert sorted(best_ride["chosen"]) == [0, 2]
    assert best_ride["covered"] == pytest.approx(200.0)
    # カバー ≥ 205 を付けると、節点 3（5 人）もカバーする {0,1} しかない
    cover_first = P.solve(cands, w, "flat", 300, budget=2, rules=r, ride_key=("flat", "mid"), objective="ride",
                          min_cover=205.0)
    assert sorted(cover_first["chosen"]) == [0, 1] and cover_first["covered"] == pytest.approx(205.0)
    split = P.plan_riders([cands[1], cands[2]], ("flat", "mid"))
    assert split[1]["shift"] == pytest.approx(25.0) and split[2]["shift"] == pytest.approx(55.0)


def test_gen_rate_by_mesh_and_bus_share():
    import pandas as pd
    m = pd.DataFrame({"age0_14": [100, 0, 0], "age15_64": [0, 100, 0], "age65p": [0, 0, 100], "age75p": [0, 0, 100]})
    g = DM.gen_rate_by_mesh(m)
    assert g[0] == pytest.approx(DM.GEN_RATE["0_14"]) and g[2] == pytest.approx(DM.GEN_RATE["75p"])
    assert DM.gen_rate_by_mesh(pd.DataFrame({"x": [1]}))[0] == pytest.approx(DM.GEN_TOTAL_TEXT)
    # 外出率 76.6% × 2.61（本文の数字）と、年齢別の値は同じくらい
    assert 1.3 < DM.GEN_RATE["75p"] < DM.GEN_RATE["65_74"] < DM.GEN_RATE["15_64"] < DM.GEN_RATE["0_14"]
    b = DM.bus_share(np.array([200, 1000, 2000, 3000, 9000]))
    assert np.all(np.diff(b[:4]) > 0) and b[0] < 0.05 and 0.4 < b[3] < 0.5
    assert DM.bus_share(np.array([3000.0]), k=3.0)[0] == pytest.approx(1.0)   # 1 で頭打ち


def test_directional_and_hourly():
    to, fr = DM.directional(1000.0)
    assert (to + fr).sum() == pytest.approx(1000.0)
    assert to[1] > fr[1] and fr[11] > to[11]          # 7 時台は駅へ、17 時台は駅から
    assert DM.hourly_share().sum() == pytest.approx(1.0)


def test_station_rho_cap_and_induced():
    rho = DM.station_rho(np.array([100.0, 100.0, 10_000.0]), np.array([100.0, 100.0, 100.0]), cap=1.5)
    mean = 10_200 / 300
    assert rho[0] == pytest.approx(1.0) and rho[2] == pytest.approx(1.5 * mean)   # 乗りかえの多い駅は頭打ち
    tag = DM.CASES[1].tag
    # 歩くより遠く感じる（d_eff > d）なら増えない
    assert DM.induced(1.0, 1.0, np.array([500.0]), np.array([100.0]), tag, 2000.0)[0] == 0.0
    t_feed = DM.feeder_gen_min(np.array([200.0]), 10.0, np.array([5.0]), tag)
    d_now = np.array([3000.0])
    assert DM.walk_gen_min(d_now, tag)[0] > t_feed[0]
    assert DM.induced(1.0, 1.0, d_now, t_feed, tag, 2000.0)[0] > 0


def test_route_riders_filters():
    dem = DM.Demand(G=np.ones(4) * 10, station=np.array([0, 0, 1, 0]), d_station=np.array([2500.0, 2500.0, 2500.0, 300.0]),
                    d_station_flat=np.zeros(4), lam={"mid": 2000.0}, rho={"mid": np.array([1.0, 1.0])},
                    U={"mid": np.ones(4) * 5}, fit={}, check={})
    far = np.array([True, False, True, True])
    dem.lam["low"], dem.rho["low"], dem.U["low"] = 2000.0, np.array([1.0, 1.0]), np.ones(4) * 5
    # バスの時間 = 200/75 + 15/2 + 6 = 16.2 分。歩く時間 = 2500/75 = 33.3 分（節点 0〜2）、300/75 = 4 分（節点 3）
    low = DM.route_riders(np.arange(4), np.full(4, 200.0), np.full(4, 6.0), 0, 15.0, dem, far, DM.CASES[0])
    # 節点 1 は既存のバスが近い、節点 2 は別の駅だがバスの方が早い、節点 3 は駅に近く歩く方が早い → 低いケースは 0 と 2
    assert low["nodes"].tolist() == [0, 2] and low["other"].tolist() == [False, True]
    assert low["shift"][0] == pytest.approx(5 * 0.75 * DM.bus_share(np.array([2500.0]))[0])
    mid = DM.route_riders(np.arange(4), np.full(4, 200.0), np.full(4, 6.0), 0, 15.0, dem, far, DM.CASES[1])
    # 中央は、いちばん近い駅がこの路線の駅の人を「歩く方が早い」で絞らない（駅に近い人は b(d) が小さいので少しだけ乗る）
    assert mid["nodes"].tolist() == [0, 2, 3] and mid["shift"][2] < mid["shift"][0]
    # 別の駅の人は、バスの方が遅ければ数えない（乗車 40 分）
    slow = DM.route_riders(np.arange(4), np.full(4, 200.0), np.full(4, 40.0), 0, 15.0, dem, far, DM.CASES[1])
    assert slow["nodes"].tolist() == [0, 3]


def test_bus_minutes():
    assert DM.bus_minutes(np.array([150.0]), 20.0, np.array([8.0]))[0] == pytest.approx(2 + 10 + 8)


def test_edge_energy_slope_and_regen():
    v = O.MIDSIZE
    flat = O.edge_energy(np.array([1000.0]), np.array([0.0]), v)[0]
    up = O.edge_energy(np.array([1000.0]), np.array([30.0]), v)[0]
    down = O.edge_energy(np.array([1000.0]), np.array([-30.0]), v)[0]
    assert flat == pytest.approx(v.kwh_per_km)
    assert up - flat > flat - down > 0                # 回生で戻るのは登りで使う分より少ない
    e = O.cycle_energy([0, 1], np.array([1000.0, 1000.0]), np.array([0.0, 30.0]), np.array([30.0, 0.0]), 60.0, v, "冬")
    assert e["climb_m"] == 30 and e["aux"] == pytest.approx(v.aux_kw["冬"])


def test_band_buses_and_loads():
    o = O.OpsRules()
    zero = np.zeros(16)
    n = O.band_buses(zero, zero, 50.0, O.MIDSIZE, o)
    assert n[1] == 3 and n[0] == 2                    # 7 時台は 20 分間隔（⌈50/20⌉）、6 時台は 30 分（⌈50/30⌉）
    busy = zero.copy()
    busy[1] = 300.0                                   # 7 時台に駅へ 300 人
    n2 = O.band_buses(busy, zero, 50.0, O.MIDSIZE, o)
    assert n2[1] == int(np.ceil(300 * 50 / (60 * O.MIDSIZE.capacity * o.design_load)))
    lf = O.loads(busy, zero, 50.0, n2, O.MIDSIZE)
    assert lf[1] <= o.design_load + 1e-9


def test_schedule_charger_kw_and_soc_trace():
    bands = [SCH.Band(f"{h}", h * 60.0, (h + 1) * 60.0, 2, 40.0) for h in range(6, 22)]
    slow = SCH.schedule_route(6.0, bands, 2, station_charge_min=5.0, range_km=120.0, charger_kw=20.0, depot_km=4.0)
    fast = SCH.schedule_route(6.0, bands, 2, station_charge_min=5.0, range_km=120.0, charger_kw=50.0, depot_km=4.0)
    assert fast.ok and fast.min_km_left > slow.min_km_left
    tr = O.soc_trace(fast, 0, 35.0, 6.0, 150.0, 0.2, 4.0)
    vals = [v for _, v in tr]
    assert vals[0] == pytest.approx(100.0) and min(vals) >= 20.0
    assert all(a <= b for (a, _), (b, _) in zip(tr, tr[1:]))   # 時刻は進むだけ
    # 充電の前の値は、走ったあとの値と同じ（計算の食い違いが無い）
    ev = next(e for e in fast.charge_events if e.bus == 0)
    assert [ev.start_min, round(100 * (0.2 + ev.km_before / 150), 1)] in tr


def test_odpt_token_env_then_file(tmp_path, monkeypatch):
    from tsh import jp_data as D
    f = tmp_path / "odpt.env"
    f.write_text("# コメント\nODPT_TOKEN=\"abc\"\nODPT_CHALLENGE_TOKEN=\n", encoding="utf-8")
    monkeypatch.setattr(D, "ODPT_ENV", f)
    monkeypatch.delenv("ODPT_TOKEN", raising=False)
    monkeypatch.delenv("ODPT_CHALLENGE_TOKEN", raising=False)
    assert D.odpt_token() == "abc"
    assert D.odpt_token("ODPT_CHALLENGE_TOKEN") is None      # 空の値は無いのと同じ
    monkeypatch.setenv("ODPT_TOKEN", "env")
    assert D.odpt_token() == "env"                             # 環境変数が先


def test_odpt_gtfs_network_error_never_prints_token(tmp_path, monkeypatch, capsys):
    import requests
    from tsh import jp_data as D
    secret = "SECRET-TOKEN-0123456789"
    monkeypatch.setenv("ODPT_TOKEN", secret)
    monkeypatch.setattr(D, "RAW", tmp_path)

    def boom(url, params=None, **kw):
        raise requests.ConnectionError(f"Max retries exceeded with url: {url}?acl:consumerKey={params['acl:consumerKey']}")

    monkeypatch.setattr(requests, "get", boom)
    assert D.odpt_gtfs() is None
    out = capsys.readouterr()
    assert secret not in out.out and secret not in out.err
    assert "ConnectionError" in out.out


def _tiny_gtfs(path):
    import zipfile
    files = {
        "calendar.txt": "service_id,monday,tuesday,wednesday,thursday,friday,saturday,sunday,start_date,end_date\n"
                        "wk,1,1,1,1,1,0,0,20260101,20271231\nsat,0,0,0,0,0,1,0,20260101,20271231\n",
        "trips.txt": "route_id,service_id,trip_id\n" + "".join(f"r,wk,t{i}\n" for i in range(5)) + "r,sat,s0\n",
        "stops.txt": "stop_id,stop_name,stop_lat,stop_lon\nA1,本町,35.45,139.60\nB1,終点,35.46,139.61\nC1,外,35.50,139.70\n",
        # 平日 5 便: 7:10, 7:40, 8:10（A1 発）、6:50（時間外）、9:00（時間外）。土曜 1 便。B1 は終点なので数えない
        "stop_times.txt": "trip_id,arrival_time,departure_time,stop_id,stop_sequence\n"
                          + "".join(f"t{i},{h},{h},A1,1\nt{i},{h},{h},B1,2\n"
                                    for i, h in enumerate(["07:10:00", "07:40:00", "08:10:00", "06:50:00", "09:00:00"]))
                          + "s0,07:30:00,07:30:00,A1,1\ns0,07:40:00,07:40:00,B1,2\n",
        "feed_info.txt": "feed_publisher_name,feed_publisher_url,feed_lang,feed_start_date,feed_end_date,feed_version\n"
                         "テスト,x,ja,20260101,20271231,v1\n",
    }
    with zipfile.ZipFile(path, "w") as z:
        for k, v in files.items():
            z.writestr(k, v)
    return path


def test_stop_frequency_counts_weekday_morning_departures(tmp_path, monkeypatch):
    from tsh import jp_data as D
    g = _tiny_gtfs(tmp_path / "g.zip")
    monkeypatch.setattr(D, "odpt_gtfs", lambda op="横浜市": g)
    stops = pd.DataFrame({"name": ["本町", "終点", "本町", "別"], "operator": ["横浜市", "横浜市", "神奈川中央交通（株）", "横浜市"],
                          "lon": [139.60, 139.61, 139.60, 139.60], "lat": [35.45, 35.46, 35.45, 35.4505]})
    f, info = D.stop_frequency(stops)
    assert f[0] == 3                       # 7:00〜8:59 の平日の発車（6:50 と 9:00 と土曜は数えない）
    assert f[1] == 0                       # 終点は発車ではない
    assert np.isnan(f[2])                  # ほかの事業者は本数が分からない（「近い」に数え続ける）
    assert np.isnan(f[3])                  # 名前が違えば照合しない
    assert info["n_known"] == 2 and info["n_low_freq"] == 2 and info["share_known"] == 0.5
    keep = ~(f < D.FREQ_MIN)
    assert keep.tolist() == [False, False, True, True]


def test_basemap_road_dedup_and_rounding():
    import networkx as nx
    from shapely import LineString
    from tsh import jp_basemap as BM
    G = nx.MultiDiGraph()
    G.add_node(1, x=139.6, y=35.45)
    G.add_node(2, x=139.601, y=35.45)
    g = LineString([(139.6, 35.45), (139.6005, 35.450001), (139.601, 35.45)])
    G.add_edge(1, 2, highway="primary", length=91.0, geometry=g)
    G.add_edge(2, 1, highway="primary", length=91.0, geometry=LineString(g.coords[::-1]))   # 両向きの道の 2 本の辺
    G.add_edge(1, 2, highway="residential", length=91.4)
    r = BM.roads(G, include_minor=False)
    assert list(r) == [1] and len(r[1]) == 1                          # 往復は 1 本、細い道は外す
    assert r[1][0] == [[139.6, 35.45], [139.601, 35.45]]             # 0.1 m のずれは単純化で消え、小数 5 桁
    assert 4 in BM.roads(G, include_minor=True)


def test_screen_demo_file(tmp_path, monkeypatch):
    import json
    from tsh import jp_screen as S
    from tsh import jp_data as D
    out = tmp_path / "results"
    out.mkdir()
    (tmp_path / "docs" / "jp").mkdir(parents=True)
    row = dict(far300=1000, riders_low=40, riders_mid=60, riders_high=80, riders_mid_per_1000_far=60.0, lon=139.6, lat=35.4)
    pd.DataFrame([dict(station="町田", city="町田市", **row), dict(station="小", city="中央区", **{**row, "riders_mid": 10})]
                 ).to_csv(out / "tokyo_screen.csv", index=False)
    pd.DataFrame([dict(station="戸塚", city="戸塚区", **row)]).to_csv(out / "yokohama_screen.csv", index=False)
    pd.DataFrame([dict(city="町田市", far300=1000, far300_share=0.2, riders_mid=60, riders_mid_per_1000_far=60.0),
                  dict(city="中央区", far300=500, far300_share=0.1, riders_mid=10, riders_mid_per_1000_far=20.0)]
                 ).to_csv(out / "tokyo_by_city.csv", index=False)
    pd.DataFrame([dict(ward="戸塚区", far300=1000, riders_mid=60)]).to_csv(out / "yokohama_by_ward.csv", index=False)
    monkeypatch.setattr(S, "OUT", out)
    monkeypatch.setattr(D, "ROOT", tmp_path)
    S.write_demo()
    txt = (tmp_path / "docs" / "jp" / "screen.js").read_text(encoding="utf-8")
    data = json.loads(txt[len("window.JP_SCREEN = "):-2])
    assert [s["station"] for s in data["stations"]] == ["町田", "戸塚"]   # 50 人未満は外す
    g = {x["name"]: x for x in data["groups"]}
    assert g["東京 23 区"]["per1000"] == 20.0 and g["東京 多摩（市町村）"]["mid"] == 60 and g["横浜市"]["far"] == 1000


def test_city_blank_definition_and_marginal():
    from tsh import jp_coverage as C
    d_stop = np.array([100.0, 400.0, 400.0, 400.0, np.inf])
    d_st = np.array([900.0, 700.0, 801.0, 800.0, np.inf])
    # バス停 300 m 以内は圏域。駅 800 m 以内（800 ちょうどを含む）も圏域。両方の外だけが交通空白
    assert C.blank_mask(d_stop, d_st).tolist() == [False, False, True, False, True]
    w = np.array([1.0, 2.0, 4.0, 8.0])
    m = C.marginal_people([np.array([0, 1]), np.array([1, 2, 2]), np.array([0, 3])], w, w * 10)
    assert m == [(3.0, 30.0), (4.0, 40.0), (8.0, 80.0)]          # 先の路線で数えた人は数えない


def test_node_age_share():
    from tsh import jp_coverage as C
    mesh = pd.DataFrame({"pop": [100.0, 0.0], "age65p": [30.0, 0.0], "age75p": [10.0, 0.0]})
    a65, a75 = C.node_age_share(mesh, np.array([0, 1, -1]))
    assert a65.tolist() == [0.3, 0.0, 0.3] and a75.tolist() == [0.1, 0.0, 0.1]
    assert C.node_age_share(pd.DataFrame({"pop": [1.0]}), np.array([0])) is None


def test_group_riders_doubles_boardings_only_operator():
    """横浜市営地下鉄（運営会社「横浜市」）の S12 は乗車人員なので 2 倍、ほかの事業者（乗降）はそのまま足す。"""
    from tsh import jp_data as D
    years = [(2023, "d23", "h23", "n23"), (2024, "d24", "h24", "n24")]
    grp = pd.DataFrame({"S12_002": ["横浜市", "東急電鉄", "東急電鉄"],
                        "d24": ["1", "1", "2"], "h24": ["1", "1", "1"], "n24": [8466, 100000, 5],
                        "d23": ["1", "1", "2"], "h23": ["1", "1", "1"], "n23": [1, 1, 1]})
    y, v, doubled = D.group_riders(grp, years)
    assert y == 2024 and v == 2 * 8466 + 100000 and doubled
    grp2 = grp.assign(S12_002=["横浜高速鉄道", "東急電鉄", "東急電鉄"])
    assert D.group_riders(grp2, years)[1] == 8466 + 100000 and not D.group_riders(grp2, years)[2]
    none = grp.assign(h24=["2", "2", "2"], h23=["2", "2", "2"])
    assert D.group_riders(none, years) is None
