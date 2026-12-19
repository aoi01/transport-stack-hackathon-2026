"""docs/evr/sim.js（電池残量・充電・費用の計算）の試験。Node で動かし、作りものの町（tests/evr_fixture.py）で確かめる。"""
import json
import math
import shutil
import subprocess
from pathlib import Path

import pytest

import evr_fixture as F
from tsh import evr_build
from tsh.evr_geo import decode_polyline

NODE = shutil.which("node")
pytestmark = pytest.mark.skipif(NODE is None, reason="node がない")
HERE = Path(__file__).resolve().parent


@pytest.fixture(scope="module")
def res(tmp_path_factory):
    root = tmp_path_factory.mktemp("evrsim")
    cfg = F.make_city(root / "city")
    data = evr_build.build(cfg, online=False, out_dir=root / "data", results_dir=root / "results", log=lambda *_: None)
    out = subprocess.run([NODE, str(HERE / "evr_sim_check.js"), str(root / "data" / "sample.js")],
                         capture_output=True, text=True, timeout=120)
    assert out.returncode == 0, out.stderr[-2000:]
    return {"data": data, "js": json.loads(out.stdout)}


def test_polyline_decodes_like_python(res):
    line = res["data"]["patterns"][0]["line"]
    pts = decode_polyline(line)
    js = res["js"]["polyline"]
    assert js["n"] == len(pts)
    assert js["first"] == pytest.approx(list(pts[0]), abs=1e-9)
    assert js["last"] == pytest.approx(list(pts[-1]), abs=1e-9)


def test_leg_energy_follows_the_stated_formula(res):
    leg = res["js"]["leg"]
    v = leg["vehicle"]
    m = v["empty_t"] * 1000 + 15 * 60                      # 乗客 15 人（基準と同じ）
    flat = v["e_flat"] * 10
    aux = (v["aux_kw"] + v["hvac"]["mild"]) * 0.5         # 30 分
    up = m * 9.80665 * (100 / 0.85) / 3.6e6
    down = m * 9.80665 * 100 * 0.60 / 3.6e6
    assert leg["up"] == pytest.approx(flat + up + aux, rel=1e-9)
    assert leg["down"] == pytest.approx(flat - down + aux, rel=1e-9)
    # 回送は乗客なし（その分だけ軽い）、空調なし
    assert leg["deadhead"] == pytest.approx(flat * (v["empty_t"] * 1000 / m) + v["aux_kw"] * 0.5, rel=1e-9)
    # 夏は空調の分だけ増える
    assert leg["summer"] - leg["up"] == pytest.approx((v["hvac"]["summer"] - v["hvac"]["mild"]) * 0.5, rel=1e-9)


def test_categories_follow_battery_midday_and_terminal_charging(res):
    c = res["js"]["cats"]
    assert c["big"] == ["A", "A"]                          # 電池が十分なら、そのまま置き換えられる
    assert c["plain"] == ["B", "D"]                        # 昼に営業所へ戻る車は昼の充電で足りる。戻らない車は足りない
    assert c["no_midday"] == ["D", "D"]
    assert c["terminals"] == ["B", "C"]                    # 折り返し場に充電器を置くと、戻らない車も足りる
    assert c["terminals_no_midday"] == ["C", "C"]
    assert c["tiny"][0] == "D"
    b, t = res["js"]["cat_detail"]
    assert b["plainMinSoc"] < 0.2 <= b["minSoc"]
    assert b["mid"] > 0 and b["term"] == 0
    assert t["term"] > 0 and t["mid"] == 0
    assert b["traceOk"] and t["traceOk"]
    for x in (b, t):
        # 夜に入れる分 = 使った分 − 途中で入れた分（朝は満充電で出る）
        assert x["need"] == pytest.approx(x["used"] - x["mid"] - x["term"], rel=1e-6)
        assert x["extra"] == 0
    assert res["js"]["extra_plain"] >= 2                   # 昼の充電がなければ 2 台とも車の取り替えが要る


def test_bigger_battery_never_leaves_more_buses_short(res):
    m = res["js"]["monotone"]
    assert all(a >= b for a, b in zip(m, m[1:]))
    assert m[0] > 0 and m[-1] == 0


def test_road_checks_depend_on_the_vehicle(res):
    r = res["js"]["roads"]
    by = {x["name"]: x for x in r["erga"]}
    # 2 系統: 高さ制限 3.2 m のガードと自動車専用道（80 km/h）を通る → エルガEV（車高 3.33 m）は走れない
    assert by["2"]["status"] == "road" and by["2"]["level"] == 3
    assert any("高さ制限 3.2 m" in s for s in by["2"]["reasons"])
    assert any("自動車専用道" in s for s in by["2"]["reasons"])
    # 道幅は初期設定では「要確認」の印だけ
    assert not any("道幅" in s for s in by["2"]["reasons"])
    assert any("道幅が基準に足りない" in s for s in by["2"]["soft"])
    # 1 系統: 幅の区分が 3.0〜5.5 m の区間（対面通行に 5.47 m 要る）→ 区分だけでは決められない
    assert by["1"]["level"] == 1 and by["1"]["reasons"] == []
    assert by["3"]["level"] == 0 and by["3"]["soft"] == []
    # 道幅で止める設定にすると、2 系統の理由に道幅が入る
    blocked = {x["name"]: x for x in r["erga_block"]}
    assert any("道幅が基準に足りない" in s for s in blocked["2"]["reasons"])
    # e-Palette（車高 2.65 m）は高さ制限に当たらないが、自動車専用道は走れない
    ep = {x["name"]: x for x in r["epalette"]}
    assert not any("高さ制限" in s for s in ep["2"]["reasons"])
    assert any("自動車専用道" in s for s in ep["2"]["reasons"])
    # 車高 3.0 m で自動車専用道も走れる車なら、走れない経路はなくなる（道幅の印は残る）
    free = {x["name"]: x for x in r["low_free"]}
    assert free["2"]["reasons"] == [] and free["2"]["level"] == 2
    assert res["js"]["road_counts"]["erga"]["R"] > 0
    assert res["js"]["road_counts"]["free"]["R"] == 0
    # 高さに余裕 0.3 m を見込むと、車高 3.0 m でも 3.2 m のガードに当たる
    mg = {x["name"]: x for x in r["margin"]}
    assert any("高さ制限 3.2 m" in s and "余裕" in s for s in mg["2"]["reasons"])


def test_depot_charging_conserves_energy_and_flattens_the_peak(res):
    d = res["js"]["depot"]
    m, u, sh, slow = d["managed"], d["unmanaged"], d["shared"], d["slow"]
    assert m["n"] == 8 and m["bins"] == 144
    for x in (m, u):
        assert x["night"] == pytest.approx(x["needSum"], rel=1e-9)
        assert x["grid"] == pytest.approx((x["night"] + x["mid"]) / 0.9, rel=1e-9)
        # 負荷の曲線を積み上げると、受電の電力量に合う（平準化しても同じ）
        assert x["unKwh"] == pytest.approx(x["grid"], rel=1e-6)
        assert x["mgKwh"] == pytest.approx(x["grid"], rel=1e-6)
        assert x["short"] == 0
    assert m["mgPeak"] < m["unPeak"]
    assert m["peak"] == m["mgPeak"] and u["peak"] == u["unPeak"]
    # 平準化しないと、8 台が同じ時間帯に 50 kW ÷ 0.9 で充電する
    assert u["unPeak"] <= 8 * 50 / 0.9 + 1e-6
    assert m["chargers"] == 8 and sh["chargers"] == max(4, sh["conc"])
    # 20 kW の充電器では朝までに終わらない車が出る
    assert slow["short"] >= 1 and slow["night"] < slow["needSum"]


def test_costs_add_up(res):
    e = res["js"]["econ"]
    t, P, V = e["t"], e["P"], e["V"]
    assert t["n"] == e["nEv"] == 8
    assert t["km"] == pytest.approx(e["dayKm"] * e["af"], rel=1e-9)
    assert t["litres"] == pytest.approx(t["km"] / V["diesel"]["km_per_l"], rel=1e-9)
    assert t["fuelYen"] == pytest.approx(t["litres"] * P["diesel_yen_l"], rel=1e-9)
    assert t["energyYen"] == pytest.approx(t["kwhGrid"] * P["elec_yen_kwh"], rel=1e-9)
    assert t["demandYen"] == pytest.approx(t["peakKw"] * P["demand_yen_kw_month"] * 12, rel=1e-9)
    assert t["saving"] == pytest.approx(t["fuelYen"] - t["energyYen"] - t["demandYen"], rel=1e-9)
    diff = V["price"] - V["diesel"]["price"]
    assert t["vehicleExtra"] == pytest.approx(8 * diff)
    assert t["vehicleSubsidy"] == pytest.approx(8 * min(V["subsidy"], diff))
    assert t["chargerYen"] == pytest.approx(t["chargers"] * (P["charger_cost"] + P["charger_work"]))
    assert t["capex"] == pytest.approx(t["vehicleExtra"] - t["vehicleSubsidy"] + t["chargerYen"] * (1 - P["charger_subsidy"]))
    assert t["lifetime"] == pytest.approx(t["saving"] * P["years"] - t["capex"])
    if t["saving"] > 0:
        assert t["payback"] == pytest.approx(t["capex"] / t["saving"])
    assert t["co2Cut"] == pytest.approx(t["litres"] * 2.62 / 1000 - t["kwhGrid"] * 0.423 / 1000, rel=1e-9)
    # 年間の電費は 3 つの季節の平均（季節の長さが同じなので単純平均）
    s = t["seasonKwhPerKm"]
    assert s["mild"] < s["summer"] < s["winter"]
    assert t["kwhPerKm"] == pytest.approx((s["mild"] + s["summer"] + s["winter"]) / 3, rel=1e-9)
    assert t["kwhGrid"] == pytest.approx(t["kwhPerKm"] * t["km"] / P["charge_eff"], rel=1e-9)
    w = res["js"]["econ_winter"]
    assert w["nEv"] < 8                                    # 冬は足りない車が増える
    assert min(w["season"].values()) < w["kwhPerKm"] < max(w["season"].values())
    mt = res["js"]["econ_maint"]
    assert mt["maint"] == pytest.approx(10 * mt["km"])
    assert mt["saving"] == pytest.approx(t["saving"] + mt["maint"], rel=1e-9)


def test_scope_picks_the_right_buses(res):
    s = res["js"]["scope"]
    assert s["all"] == s["eligible"] == 8
    assert s["depotEligible"] == 8 and s["depotN"] == 2    # 営業所で絞ってから台数で絞る
    assert sorted(s["pool3"]) == s["count3"]              # 台数で絞ると、走行距離の長い車から選ぶ
    assert s["route"] and 0 < s["routeN"] <= 8
    assert s["none"] == {"n": 0, "capex": 0, "peak": 0, "chargers": 0}


def test_terminal_charger_proposal_reduces_the_shortfall(res):
    p = res["js"]["propose"]
    assert p["targets"] == p["dBefore"] > 0
    assert 1 <= len(p["sites"]) <= 5
    fixed = [s["fixed"] for s in p["sites"]]
    assert fixed == sorted(fixed) and fixed[-1] == p["fixed"]
    for s in p["sites"]:
        assert 0 <= s["terminal"] < p["nTerminals"]
        assert s["kwh"] > 0 and s["visits"] > 0 and s["ports"] >= 1
    assert len({s["terminal"] for s in p["sites"]}) == len(p["sites"])
    # 候補どおりに置くと、足りない車がその数だけ減る
    assert p["dAfter"] == p["dBefore"] - p["fixed"]
    assert p["cAfter"] == p["fixed"]
