"""問題4: induced_summary.json の数字で文書を書きかえる
（docs/p4_induced_demand.md、技術ノート 9.5 節、README の 3 行）。

  python -m tsh.p4_induced_docs     # results/p4/induced/induced_summary.json から文書だけ作り直す
（python -m tsh.p4_induced は計算のあとにこれを呼ぶ）。

- docs/p4_induced_demand.md は docs/templates/p4_induced_demand.md の {{key}} を埋めて丸ごと作る。
- 技術ノートは <!-- p4-induced:tech --> 〜 <!-- /p4-induced:tech --> の間だけを置きかえる（印の外は触らない）。
- README は表の中なので印を置けない（表が切れる）。行の書き出し（README_ROWS の正規表現）で 1 行ずつ置きかえる。
- 改行（LF / CRLF）はファイルのものを保つ。
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

from . import common as C

ROOT = Path(__file__).resolve().parents[2]
SUMMARY = C.RESULTS / "p4" / "induced" / "induced_summary.json"
DOC = ROOT / "docs" / "p4_induced_demand.md"
DOC_TEMPLATE = ROOT / "docs" / "templates" / "p4_induced_demand.md"
TECH = ROOT / "docs" / "p4_technical_note.md"
README = ROOT / "README.md"

# 行末の \ は次の行とつなぐ（表の 1 行を 120 字で折るため）
TECH_95 = """\
### 9.5 Riders the feeders create (induced demand) and how the {{fleet}} buses are used
The estimate above counts only today's metro users. Feeders also shorten the trip to the station for the {{newly}}
newly served people, and people who live closer to a station use the metro more. We estimate that distance decay
from our own data — per-resident station use (DMRC footfall / WorldPop catchment) regressed on how far each
station's residents live, controlling for distance from Rajiv Chowk: g(d) = exp(−d/λ), **λ = {{lam_fit}} m**
(bootstrap 10–90%: {{lam_p10}}–{{lam_p90}} m, {{stations_used}} stations). The feeder's generalised access time
(walk to stop + wait at half the headway + ride + boarding penalty, weights from UK DfT TAG M3.2 Table 1;
Wardman 2004) is converted to the walking distance that feels the same, and each newly served cell gets the use
rate of that distance instead of its own (`python -m tsh.p4_induced`, `docs/p4_induced_demand.md`,
`results/p4/induced/`). Of the {{fleet}} buses, **{{floor}} are the floor** needed to run every route every 20 minutes
all day and {{demand}} follow demand. Sharing them by estimated riders instead of population (same `allocate_buses`)
puts {{rid_low_at_floor}} of the {{nlow}} low-ridership routes at the floor and moves {{moved}} buses to the busy ones.

| | Low | Mid | High |
|---|---|---|---|
| Induced riders per weekday | {{ind_low}} | **{{ind_mid}}** | {{ind_high}} |
| Total with the conservative {{ex}} | {{tot_low}} | **{{tot_mid}}** | {{tot_high}} |
| Riders per bus / per bus-km | {{rpb_low}} / {{rpbk_low}} | **{{rpb_mid}} / {{rpbk_mid}}** | \
{{rpb_high}} / {{rpbk_high}} |
| Weights walk / wait / bus ride, boarding penalty, λ | \
{{w_walk_low}} / {{w_wait_low}} / {{w_ivt_low}}, {{b_low}} min, {{lam_low}} m | \
{{w_walk_mid}} / {{w_wait_mid}} / {{w_ivt_mid}}, {{b_mid}} min, {{lam_mid}} m | \
{{w_walk_high}} / {{w_wait_high}} / {{w_ivt_high}}, {{b_high}} min, {{lam_high}} m |

| Fleet shared by (daily demand, approximation) | Population (α = 15%, as planned) | Estimated riders (mid) |
|---|---|---|
| {{nlow}} routes with < {{low_th}} riders/day: buses (of which floor) | {{pop_low_buses}} ({{pop_low_floor}}) | \
**{{rid_low_buses}} ({{rid_low_floor}})**, {{rid_low_at_floor}} of {{nlow}} at the floor |
| Extra buses on the top 20 routes ({{top20_share}}% of riders) | {{pop_top20}} | {{rid_top20}} |
| Average wait, weighted by estimated riders | {{wait_pop}} min | **{{wait_rid}} min** |
| Fullest bus at the peak (share of 63 places) | {{lf_pop}} | {{lf_rid}} |

The decay is fitted across stations, so central stations (residents close by, many non-resident users) may still
make it look steeper than it is; the range shows this. The wait comparison uses estimated riders as weights, which
favours the rider-based allocation by construction.
"""

README_ROWS = {   # 行の書き出し（正規表現）→ 置きかえる 1 行
    r"\| Riders per weekday \(estimate\) \|":
        "| Riders per weekday (estimate) | **{{tot_mid}}** ({{tot_low}}–{{tot_high}} over "
        "the range of new trips): {{ex}} existing metro users switching + {{ind_mid}} new metro trips the feeders "
        "create ({{ind_low}}–{{ind_high}}); **{{rpb_mid}} per bus** ({{rpb_low}}–{{rpb_high}}), "
        "{{rpbk_mid}} per bus-km |",
    r"\| How the [\d,]+ buses are used \|":
        "| How the {{fleet}} buses are used | {{floor}} run every route every 20 min "
        "all day (the floor); {{demand}} follow demand |",
    r"\| New riders the feeders create\? \|":
        "| New riders the feeders create? | Distance decay of metro use fitted on "
        "our data (λ = {{lam_fit}} m) + TAG M3.2 weights for walk, wait and ride: +{{ind_mid}} per weekday "
        "({{ind_low}}–{{ind_high}}). Sharing buses by estimated riders instead of population puts {{rid_low_at_floor}} "
        "of {{nlow}} low-ridership routes at the 20-min floor and cuts the rider-weighted wait from {{wait_pop}} to "
        "{{wait_rid}} min | [`docs/p4_induced_demand.md`](docs/p4_induced_demand.md) |",
}


def _n(x: float) -> str:
    return f"{round(x):,}"


def _w(x: float) -> str:
    """重み: 1.75 → "1.75"、2.0 → "2.0"。"""
    s = f"{x:.2f}".rstrip("0")
    return s + "0" if s.endswith(".") else s


def values(s: dict) -> dict[str, str]:
    """induced_summary.json → 文書に入れる文字列（3 桁区切り、小数の桁はそろえる）。"""
    ind, tot, rpb, rpbk = (s[k] for k in ("induced_daily_riders", "total_daily_riders", "riders_per_bus",
                                          "riders_per_bus_km"))
    dec, fl, al = s["decay"], s["fleet_split"], s["allocation_compare"]
    pop, rid = al["population_alpha15"], al["estimated_riders"]
    lt = s["low_riders_threshold"]
    v = {"stations": _n(s["plan"]["stations"]), "routes": _n(s["plan"]["routes"]), "fleet": _n(fl["buses"]),
         "bus_km": _n(s["plan"]["bus_km_per_day"]), "newly": _n(s["newly_served_people"]),
         "ex": _n(s["existing_daily_riders"]), "ex_rpb": f"{s['existing_riders_per_bus']:.1f}",
         "ratio_mid": f"{tot['mid'] / s['existing_daily_riders']:.1f}",
         "floor": _n(fl["floor_buses"]), "demand": _n(fl["demand_buses"]), "low_th": _n(lt),
         "nlow": _n(fl[f"routes_under_{lt}_riders_mid"]), "plan_low_buses": _n(fl["buses_on_those_routes"]),
         "plan_low_floor": _n(fl["floor_buses_on_those_routes"]),
         "plan_low_at_floor": _n(fl["those_routes_at_floor"]),
         "top20_share": f"{fl['top_20_routes_by_total_mid']['share_of_riders_%']:.1f}",
         "stations_used": _n(dec["stations_used"]), "lam_fit": _n(dec["lambda_m_fit"]),
         "kappa": f"{dec['cbd_coef_per_km']:.4f}".replace("-", "−"),
         "g_ratio": f"{dec['g_ratio_2km_over_500m_mid']:.3f}",
         "n_boot": _n(s["assumptions"]["n_bootstrap"]), "detour": f"{s['assumptions']['walk_detour']:g}",
         "walk_speed": f"{s['assumptions']['walk_m_per_min']:g}",
         "people_gain": _n(s["people_gaining_access_mid"]), "eff_med": _n(s["median_effective_distance_m_mid"]),
         "top10_ind": f"{s['top_10_routes_share_of_induced_mid_%']:.1f}",
         "moved": _n(pop["buses_on_those_routes"] - rid["buses_on_those_routes"])}
    for q, k in zip((10, 50, 90), dec["lambda_m_bootstrap_p10_p50_p90"], strict=True):
        v[f"lam_p{q}"] = _n(k)
    for sc in s["scenarios"]:
        n = sc["name"]
        v |= {f"ind_{n}": _n(ind[n]), f"tot_{n}": _n(tot[n]), f"rpb_{n}": f"{rpb[n]:.1f}",
              f"rpbk_{n}": f"{rpbk[n]:.3f}",
              f"zero_{n}": _n(s["routes_with_no_induced"][n]), f"lam_{n}": _n(dec["lambda_m_used"][n]),
              f"w_walk_{n}": _w(sc["w_walk"]), f"w_wait_{n}": _w(sc["w_wait"]),
              f"w_ivt_{n}": _w(sc["w_ivt"]), f"b_{n}": f"{sc['boarding_min']:g}"}
    for tag, a in (("pop", pop), ("rid", rid)):
        v |= {f"{tag}_low_buses": _n(a["buses_on_those_routes"]),
              f"{tag}_low_floor": _n(a["floor_buses_on_those_routes"]),
              f"{tag}_low_at_floor": _n(a["those_routes_at_floor"]),
              f"{tag}_top20": _n(a["demand_buses_on_top_20_routes"]),
              f"wait_{tag}": f"{a['mean_wait_min']:.2f}", f"lf_{tag}": f"{a['max_peak_load_factor']:.3f}",
              f"over_{tag}": _n(a["routes_over_capacity"]), f"{tag}_floor": _n(a["floor_buses"]),
              f"{tag}_demand": _n(a["demand_buses"]),
              f"rpbq_{tag}": " / ".join(f"{x:.1f}" for x in a["riders_per_bus_p10_p50_p90"])}
    return v


def render(template: str, vals: dict[str, str]) -> str:
    """{{key}} を埋める。無いキーがあれば KeyError（数字の抜けを見逃さない）。"""
    return re.sub(r"\{\{(\w+)\}\}", lambda m: vals[m.group(1)], template)


def replace_block(text: str, name: str, body: str) -> str:
    """<!-- p4-induced:name --> と <!-- /p4-induced:name --> の間を body にする。印が無ければ ValueError。"""
    pat = re.compile(rf"(<!-- p4-induced:{name} -->\n).*?(<!-- /p4-induced:{name} -->)", re.S)
    if not pat.search(text):
        raise ValueError(f"印 p4-induced:{name} が見つからない")
    return pat.sub(lambda m: m.group(1) + body + m.group(2), text, count=1)


def replace_row(text: str, prefix: str, line: str) -> str:
    """書き出しが prefix（正規表現）の行を 1 行だけ line にする。無い・2 行以上なら ValueError。"""
    pat = re.compile(rf"^{prefix}.*$", re.M)
    if len(pat.findall(text)) != 1:
        raise ValueError(f"行 {prefix} がちょうど 1 つではない")
    return pat.sub(lambda m: line, text)


CRLF, LF = "\r\n", "\n"


def _read(path: Path) -> tuple[str, str]:
    raw = path.read_bytes().decode("utf-8")
    return raw.replace(CRLF, LF), (CRLF if CRLF in raw else LF)


def _write(path: Path, text: str, nl: str = LF) -> None:
    path.write_bytes(text.replace(LF, nl).encode("utf-8"))


def update_docs(summary: dict) -> list[Path]:
    """3 つの文書を書きかえる。返り値: 書いたファイル。"""
    v = values(summary)
    tpl, _ = _read(DOC_TEMPLATE)
    nl = _read(DOC)[1] if DOC.exists() else LF
    _write(DOC, render(tpl, v), nl)
    tech, nl = _read(TECH)
    _write(TECH, replace_block(tech, "tech", render(TECH_95, v)), nl)
    rd, nl = _read(README)
    for prefix, line in README_ROWS.items():
        rd = replace_row(rd, prefix, render(line, v))
    _write(README, rd, nl)
    return [DOC, TECH, README]


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    for p in update_docs(json.loads(SUMMARY.read_text(encoding="utf-8"))):
        print("updated", p)


if __name__ == "__main__":
    main()
