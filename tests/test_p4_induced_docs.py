"""tsh.p4_induced_docs のテスト（文書の数字の差し替え）。"""
from __future__ import annotations

import re

import pytest

from tsh import p4_induced_docs as DOCS


def _summary() -> dict:
    sc = [{"name": n, "w_walk": w, "w_wait": 2.0, "w_ivt": 1.2, "boarding_min": 5.0, "lam_q": 50}
          for n, w in (("low", 1.5), ("mid", 1.75), ("high", 2.0))]
    alloc = {"buses_on_those_routes": 255, "floor_buses_on_those_routes": 158, "those_routes_at_floor": 14,
             "demand_buses_on_top_20_routes": 70, "mean_wait_min": 4.75, "max_peak_load_factor": 0.276,
             "routes_over_capacity": 0, "floor_buses": 304, "demand_buses": 196,
             "riders_per_bus_p10_p50_p90": [0.3, 10.8, 91.1]}
    plan = {"floor_buses": 305, "demand_buses": 195, "routes_under_50_riders": 49, "buses_on_low_rider_routes": 157,
            "low_rider_routes_at_floor": 48, "mean_wait_min": 5.82, "mean_wait_riders_min": 3.69,
            "mean_wait_newly_served_min": 6.21, "riders_daily_total_mid": 18433, "riders_daily_existing": 8517,
            "riders_daily_induced_mid": 9916, "riders_per_bus_mid": 36.9, "max_peak_load_factor": 0.301,
            "min_km_left_incl_depot": 26.6, "chargers_total": 118}
    return {
        "induced_daily_riders": {"low": 2211, "mid": 7898, "high": 18517},
        "total_daily_riders": {"low": 10853, "mid": 16540, "high": 27159},
        "riders_per_bus": {"low": 21.7, "mid": 33.1, "high": 54.3},
        "riders_per_bus_km": {"low": 0.14, "mid": 0.214, "high": 0.351},
        "existing_daily_riders": 8642, "existing_riders_per_bus": 17.3, "people_gaining_access_mid": 177862,
        "routes_with_no_induced": {"low": 69, "mid": 48, "high": 30}, "top_10_routes_share_of_induced_mid_%": 76.6,
        "median_effective_distance_m_mid": 1506, "newly_served_people": 763791,
        "plan": {"routes": 95, "stations": 57, "bus_km_per_day": 77419}, "low_riders_threshold": 50,
        "decay": {"stations_used": 182, "lambda_m_fit": 696, "cbd_coef_per_km": -0.0215,
                  "lambda_m_bootstrap_p10_p50_p90": [431, 696, 1238],
                  "lambda_m_used": {"low": 1238, "mid": 696, "high": 431}, "g_ratio_2km_over_500m_mid": 0.116},
        "fleet_split": {"floor_buses": 303, "demand_buses": 197, "buses": 500, "routes_under_50_riders_mid": 53,
                        "buses_on_those_routes": 258, "floor_buses_on_those_routes": 158, "those_routes_at_floor": 12,
                        "top_20_routes_by_total_mid": {"share_of_riders_%": 78.9, "share_of_demand_buses_%": 35.0}},
        "allocation_compare": {"population_alpha15": alloc,
                               "estimated_riders": alloc | {"buses_on_those_routes": 161, "those_routes_at_floor": 50,
                                                            "mean_wait_min": 3.41}},
        "scenarios": sc, "assumptions": {"walk_m_per_min": 75.0, "walk_detour": 1.3, "n_bootstrap": 500},
        "plan_vs_population": {"ours": plan, "fleet_by_population": plan | {"mean_wait_riders_min": 4.4},
                               "fleet_iterations": [{"iteration": 1, "abs_bus_change": 192},
                                                    {"iteration": 2, "abs_bus_change": 0}]},
    }


def test_values_format():
    v = DOCS.values(_summary())
    assert v["tot_mid"] == "16,540" and v["rpbk_mid"] == "0.214" and v["lam_p90"] == "1,238"
    assert v["kappa"] == "−0.0215" and v["ratio_mid"] == "1.9"
    assert v["v_w2"] == "3.69" and v["p_w2"] == "4.40" and v["v_low_floor"] == "48" and v["v_lf"] == "0.301"
    assert v["iters"].startswith("1 回目 192 台、2 回目 0 台")


def test_values_requires_plan_comparison():
    s = _summary()
    s["plan_vs_population"] = {}
    with pytest.raises(ValueError):
        DOCS.values(s)


def test_render_fills_and_rejects_unknown_keys():
    assert DOCS.render("a {{x}} b {{x}}", {"x": "1"}) == "a 1 b 1"
    with pytest.raises(KeyError):
        DOCS.render("{{missing}}", {})


def test_all_templates_render_with_summary_values():
    v = DOCS.values(_summary())
    for tpl in [DOCS.DOC_TEMPLATE.read_text(encoding="utf-8"), DOCS.TECH_96, *DOCS.README_ROWS.values()]:
        out = DOCS.render(tpl, v)
        assert not re.search(r"\{\{\w+\}\}", out)


def test_replace_block_only_inside_markers():
    t = "head\n<!-- p4-induced:x -->\nold\n<!-- /p4-induced:x -->\ntail\n"
    assert DOCS.replace_block(t, "x", "new\n") == "head\n<!-- p4-induced:x -->\nnew\n<!-- /p4-induced:x -->\ntail\n"
    with pytest.raises(ValueError):
        DOCS.replace_block(t, "y", "new\n")


def test_replace_row_needs_exactly_one_match():
    t = "| a |\n| How the 500 buses are used | x |\n| b |\n"
    out = DOCS.replace_row(t, r"\| How the [\d,]+ buses are used \|", "| How the 480 buses are used | y |")
    assert out == "| a |\n| How the 480 buses are used | y |\n| b |\n"
    with pytest.raises(ValueError):
        DOCS.replace_row(t + t, r"\| a \|", "z")


def test_readme_rows_still_match_their_own_output():
    v = DOCS.values(_summary())
    for prefix, line in DOCS.README_ROWS.items():
        assert re.match(prefix, DOCS.render(line, v))      # 2 回目の差し替えでも同じ行が見つかる
