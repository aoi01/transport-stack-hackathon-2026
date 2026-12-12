"""日本版（横浜市）: 採算の試算（jp_finance）のテスト。results/jp と docs/jp/data.js（リポジトリにある結果）だけを使う。"""
import math

import pandas as pd
import pytest

from tsh import jp_finance as F


def test_every_published_param_has_a_source():
    for p in F.PARAMS:
        assert p.kind in ("公表値", "公表値から計算", "仮定"), p.key
        if p.kind != "仮定":
            assert p.source.startswith("https://"), p.key
        assert p.low <= p.value <= p.high or (p.low == 0 and p.high == 0), p.key


def test_ev_factor_and_yield_follow_the_published_numbers():
    # BOLDLY の 10 年総額: EV 2 億 1,380 万円 / ふつう 1 億 8,580 万円。国の補助は初期費用の差 2,500 万円の 2/3
    assert F.P["ev_factor"] == pytest.approx((21_380 - 2 / 3 * 2_500) / 18_580, abs=1e-4)
    assert F._EV_NOSUB == pytest.approx(1.1507, abs=1e-4)
    # 市営バス R7: 乗車料収入 181.63 億円 ÷ (317,165 人 × 365 日)
    assert F.P["yield"] == pytest.approx(156.9, abs=0.1)
    # 6 時台・20〜21 時台は PT 調査の出発時刻の 1 割ほど
    assert 0.09 < F.P["late_share"] < 0.12


def test_needed_riders_roundtrip():
    cost = 5e7
    n = F.needed_riders(0.5, cost, 160.0, days=300)
    assert n * 300 * 160.0 / cost == pytest.approx(0.5)


def test_drivers_formula():
    # 1 年の労働時間ぶんの運転（勤務のゆとり込み）でちょうど 1 人
    assert F.drivers(F.P["driver_hours"] / 365 / F.P["roster"]) == pytest.approx(1.0)


def test_choose_mode_takes_the_smallest_deficit():
    days = 300
    # ほとんど乗らない系統は固定も予約型も使わず、タクシーの運賃補助だけ
    m = F.choose_mode(5, fixed=(1e8, 1e5), drt_cost_h=6000, days=days)
    assert m["mode"] == "タクシーの運賃補助"
    # よく乗る系統で固定のバスが安いなら固定
    m = F.choose_mode(1000, fixed=(5e7, 4e7), drt_cost_h=6000, days=days)
    assert m["mode"] == "固定の EV バス"
    # 中くらいの系統で固定がとても高いなら、予約型かタクシーのうち赤字の小さい方
    m = F.choose_mode(100, fixed=(1e9, 1e6), drt_cost_h=3000, days=days)
    assert m["mode"] in ("予約型の乗合", "タクシーの運賃補助")
    drt = F.drt_cost(F.drt_vehicles(100), 3000) - 100 * days * F.P["drt_yield"]
    taxi = 100 * days * (F.P["taxi_fare"] - F.P["taxi_pay"])
    assert m["cost"] - m["revenue"] == pytest.approx(min(drt, taxi))
    assert F.drt_vehicles(0) == 0 and F.drt_vehicles(61) == 2


def test_route_table_matches_the_plan():
    r = F.route_table()
    assert len(r) == 27 and int(r.buses.sum()) == 50
    assert r.riders_mid.sum() == pytest.approx(2819.8, abs=0.5)
    assert int(r.covered.sum()) == pytest.approx(207_721, abs=3)
    assert r.timetable.all()
    assert (r.covered_blank <= r.covered).all()
    alt = F.route_table(plan="tradeoff|eps=0.9")
    assert int(alt.buses.sum()) == 50
    assert alt.riders_mid.sum() == pytest.approx(5800, abs=1)


def test_stack_improves_step_by_step_and_keeps_everyone_supported():
    r = F.route_table()
    sc, per_route = F.scenarios(r, F.route_table(plan="tradeoff|eps=0.9"))
    main = sc[sc.step <= 4].sort_values("step")
    assert list(main.step) == [0, 1, 2, 3, 4]
    assert main.ratio.is_monotonic_increasing
    s0 = main.iloc[0]
    km = r.km_day.sum() * 365
    assert s0.cost_oku * 1e8 == pytest.approx(km * F.P["cost_km"] * F.P["ev_factor"])
    # 乗り物を変えても、交通空白の人はタクシーの運賃補助を含めて全員だれかが支える
    assert (main.covered_blank + main.covered_blank_taxi == main.blank_all).all()
    # 系統ごとの選び方は、どの系統も 3 つのうち 1 つ
    assert set(per_route["mode"]) <= {"固定の EV バス", "予約型の乗合", "タクシーの運賃補助"}
    assert not math.isnan(float(s0.deficit_per_blank))


def test_finance_demo_build_matches_tables():
    from tsh import jp_finance_demo as FD
    d = FD.build()
    sc = pd.read_csv(FD.RES / "finance_scenarios.csv")
    assert [x["step"] for x in d["steps"]] == sc.step.tolist()
    assert abs(d["steps"][0]["ratio"] - sc.ratio.iloc[0]) < 1e-4
    assert len(d["routes"]) == len({r["route"] for r in d["routes"]})
    assert set(d["thresholds"]) >= {"おでかけシャトル 3 年目"}
