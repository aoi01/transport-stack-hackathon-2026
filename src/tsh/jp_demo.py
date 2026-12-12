"""日本版: 計画の結果を results/jp/ の表と docs/jp/data.js（デモの材料。オフラインで開けるよう JS で埋め込む）に書く。

tsh.jp_plan.run から呼ぶ。数字はすべて計算の結果から入れる（手で書いた数字は無い）。
"""
from __future__ import annotations

import json
import math

import numpy as np
import pandas as pd

from . import jp_data as D

ODPT_NOTE = ("公共交通オープンデータセンターの基本ライセンスのデータ（横浜市営バスの GTFS など）は、"
             "この版では使っていない（ODPT_TOKEN が無い環境で作ったため）。使うときは: センターが提供するデータであること、"
             "正確性・完全性は保証されないこと、データの内容について交通事業者へ直接問い合わせないこと、を守る。")


def _route_coords(drive, edges: list) -> list:
    out = []
    for e in edges:
        cs = drive.coords[e]
        if out and tuple(out[-1]) == tuple(cs[0]):
            cs = cs[1:]
        elif out and tuple(out[-1]) == tuple(cs[-1]):
            cs = cs[::-1][1:]
        out.extend([list(p) for p in cs])
    return out


def write(result, rules, st, mesh, pop, mesh_of, d_flat, d_slope, walk, drive, stops, pools, scen, sens, names,
          area, wards, dem=None, trade=None, ops=None, d_freq=None) -> None:
    from .jp_plan import RESULTS, DOCS, checks, covered_nodes
    DOCS.mkdir(parents=True, exist_ok=True)
    # メッシュごとのバスが遠い人
    m = len(mesh)
    ok = mesh_of >= 0
    agg = {}
    DIST = {"flat": d_flat, "slope": d_slope, "freq": d_freq if d_freq is not None else d_flat}
    for mode, dist in DIST.items():
        for t in (rules.walk_m, rules.walk_m_compare):
            v = np.zeros(m)
            sel = ok & (dist > t)
            np.add.at(v, mesh_of[sel], pop[sel])
            agg[f"{int(t)}_{mode}"] = v
    rail = np.zeros(m)
    if dem is not None:
        np.add.at(rail, mesh_of[ok], dem.U["mid"][ok])
    # 節点のないメッシュの人口は最寄りの節点に配ったので、上の集計から漏れる分は「メッシュの人口 − 節点の和」で見せない
    meshes = [[round(r.w, 6), round(r.s, 6), round(r.e, 6), round(r.n, 6), int(round(r.pop))] +
              [int(round(agg[k][i])) for k in ("300_flat", "300_slope", "400_flat", "400_slope")] + [int(round(rail[i]))]
              + [int(round(agg["300_freq"][i]))]
              for i, r in enumerate(mesh.itertuples())]
    # 路線（どれかの案で選ばれたもの）
    routes = {}
    station_rows = []
    check_rows = []
    scen_out = {}
    for key, r in scen.items():
        variant, f, t, mode = key.split("|")
        cands, log = pools[variant]
        w = pop * (DIST[mode] > float(t))
        chosen = [cands[c] for c in r["chosen_cid"]]
        covered_any = np.zeros(len(w), bool)
        ids = []
        for c in chosen:
            rid = f"{variant}-{c.cid}"
            k = covered_nodes(c, mode, float(t))
            solo = float(w[k].sum())
            marg = float(w[k[~covered_any[k]]].sum())
            covered_any[k] = True
            if rid not in routes:
                routes[rid] = _route_props(c, rid, variant, st, drive, names, rules)
            routes[rid].setdefault("people", {})[key] = {"solo": round(solo), "marginal": round(marg)}
            if "riders" in r:
                routes[rid].setdefault("riders", {})[key] = {
                    cs: {"shift": round(v[c.cid]["shift"], 1), "induced": round(v[c.cid]["induced"], 1),
                         "other": round(v[c.cid].get("other", 0.0), 1)}
                    for cs, v in r["riders"].items()}
            ids.append(rid)
            for name, v in checks(c, rules).items():
                check_rows.append({"scenario": key, "route": rid, "station": st.loc[c.station, "name"], "constraint": name,
                                   "value": v["value"], "limit": v["limit"], "unit": v["unit"], "ok": v["ok"],
                                   "note": v.get("note", "")})
        # 案全体の制約（台数、駅ごとの充電器）
        check_rows.append({"scenario": key, "route": "（案全体）", "station": "", "constraint": "台数の合計",
                           "value": r["buses_used"], "limit": int(f), "unit": "台", "ok": r["buses_used"] <= int(f),
                           "note": "予備車は含まない"})
        per = pd.Series([c.chargers for c in chosen], index=[c.station for c in chosen], dtype=float).groupby(level=0).sum()
        for s_, v in per.items():
            check_rows.append({"scenario": key, "route": "（駅）", "station": st.loc[s_, "name"],
                               "constraint": "駅の充電器の合計", "value": int(v), "limit": rules.max_chargers,
                               "unit": "基", "ok": v <= rules.max_chargers, "note": ""})
        rsum = {cs: {"shift": round(sum(x["shift"] for x in v.values())), "induced": round(sum(x["induced"] for x in v.values()))}
                for cs, v in r.get("riders", {}).items()}
        scen_out[key] = {"routes": ids, "riders": rsum, "covered": round(r["covered"]), "upper_bound": round(r["upper_bound"]),
                         "gap": r["gap"], "buses_used": r["buses_used"], "stage": r["stage"],
                         "stage1_covered": round(r.get("stage1_covered", r["covered"])),
                         "far_people": round(float(w.sum())), "status": r["status"], "solve_s": r["solve_s"],
                         "n_candidates": r["n_candidates"]}
        # 駅ごとの理由
        reasons = station_reasons(st, cands, log, chosen, w, mode, float(t), int(f), rules)
        for s_, txt in reasons.items():
            station_rows.append({"scenario": key, "station": st.loc[s_, "name"], **txt})
        scen_out[key]["reasons"] = {int(s_): txt for s_, txt in reasons.items()}
    if ops is not None:
        check_rows += ops["checks"]
    checks_df = pd.DataFrame(check_rows)
    checks_df.to_csv(RESULTS / "route_checks.csv", index=False)
    pd.DataFrame(station_rows).to_csv(RESULTS / "station_reasons.csv", index=False)
    narrow = narrow_summary(scen, pools, routes)
    pd.DataFrame(narrow["routes"]).to_csv(RESULTS / "narrow_roads.csv", index=False)
    summary = {**{k: v for k, v in result.items()}, "scenarios": {k: {kk: vv for kk, vv in v.items() if kk != "reasons"}
                                                                for k, v in scen_out.items()},
               "narrow": {k: v for k, v in narrow.items() if k != "routes"},
               "checks_all_ok": bool(checks_df["ok"].all()), "n_check_rows": len(checks_df),
               "n_check_ng": int((~checks_df["ok"].astype(bool)).sum()),
               "ops": {f: {k: v for k, v in o.items() if k not in ("routes", "stations", "depots")}
                       for f, o in (ops or {}).items() if f != "checks"},
               "tradeoff": [{k: v for k, v in t.items() if k != "chosen_cid"} for t in (trade or [])]}
    (RESULTS / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=1, default=_np), encoding="utf-8")
    data = {
        "summary": summary,
        "sources": [{"key": k, "name": n, "url": u, "time": t, "license": li} for k, n, u, t, li in D.SOURCES],
        "odpt_note": D.ODPT_NOTICE if result.get("freq", {}).get("n_known") else ODPT_NOTE,
        "odpt_used": bool(result.get("freq", {}).get("n_known")),
        "wards": [{"name": r.ward, "geom": _simplify(r.geometry)} for r in wards.itertuples()],
        # iterrows の r.name は行の番号（Series の名前）なので、駅名は r["name"] で読む（2026-12-12 まで駅名が番号になっていた）
        "stations": [{"i": i, "name": r["name"], "lines": r.lines, "lon": round(r.lon, 6), "lat": round(r.lat, 6),
                      "riders": int(r.riders), "year": None if pd.isna(r.riders_year) else int(r.riders_year)}
                     for i, r in st.iterrows()],
        "bus_stops": [[round(x, 5), round(y, 5)] for x, y in zip(stops["lon"], stops["lat"], strict=True)],
        "meshes": meshes,
        "routes": routes,
        "scenarios": scen_out,
        "sensitivity": sens.to_dict("records"),
        "checks": check_rows,
        "narrow": narrow,
        "demand": _demand_payload(dem) if dem is not None else None,
        "trade": trade or [],
        "ops": {str(f): o for f, o in (ops or {}).items() if f != "checks"},
    }
    if dem is not None:
        _demand_routes_csv(scen, pools, st, RESULTS)
    js = "window.JP_DATA = " + json.dumps(data, ensure_ascii=False, separators=(",", ":"), default=_np) + ";\n"
    (DOCS / "data.js").write_text(js, encoding="utf-8")
    print("書いた:", DOCS / "data.js", f"{len(js) / 1e6:.1f} MB")


def _np(o):
    if isinstance(o, (np.integer,)):
        return int(o)
    if isinstance(o, (np.floating,)):
        return None if not math.isfinite(o) else float(o)
    if isinstance(o, np.bool_):
        return bool(o)
    raise TypeError(type(o))


def _simplify(geom) -> list:
    g = geom.simplify(0.0005)
    polys = [g] if g.geom_type == "Polygon" else list(g.geoms)
    return [[[round(x, 5), round(y, 5)] for x, y in p.exterior.coords] for p in polys]


def _route_props(c, rid, variant, st, drive, names, rules) -> dict:
    from .jp_plan import checks
    coords = _route_coords(drive, c.edges)
    far = None
    if c.far_node is not None:
        far = [round(float(drive.lon[c.far_node]), 6), round(float(drive.lat[c.far_node]), 6)]
    return {"id": rid, "variant": variant, "station": int(c.station), "station_name": st.loc[c.station, "name"],
            "kind": c.kind, "cycle_km": round(c.cycle_km, 2), "out_km": round(c.out_km, 2), "back_km": round(c.back_km, 2),
            "run_min": round(c.run_min, 1), "layover_min": c.layover_min, "cycle_min": round(c.cycle_min, 1),
            "buses": c.buses, "chargers": c.chargers, "daily_km_per_bus": round(c.daily_km_per_bus, 1),
            "deficit_kwh": round(c.deficit_kwh, 1), "depot_km": round(c.depot_km, 1),
            "overlap": round(c.overlap, 3), "overlap_with": names.get(c.overlap_with, "") if c.overlap_with != "" else "",
            "narrow_m": round(c.narrow_m), "unknown_major_m": round(c.unknown_major_m),
            "far_end": far, "dead_end": c.dead_end, "stops": c.stop_ll, "coords": coords,
            "cycle_kwh": {k: round(v, 1) for k, v in c.cycle_kwh.items()}, "climb_m": round(c.climb_m),
            "checks": checks(c, rules)}


def station_reasons(st, cands, log, chosen, w, mode, t, fleet, rules) -> dict:
    """駅ごとに「路線が付いた / 付かなかった理由」。"""
    from .jp_plan import _feasible, covered_nodes
    by = {}
    for c in cands:
        by.setdefault(c.station, []).append(c)
    chosen_by = {}
    for c in chosen:
        chosen_by.setdefault(c.station, []).append(c)
    ppb_chosen = [float(w[covered_nodes(c, mode, t)].sum()) / c.buses for c in chosen] or [0.0]
    cutoff = min(ppb_chosen)
    lg = log.set_index("station")
    out = {}
    for s in range(len(st)):
        if s in chosen_by:
            cs = chosen_by[s]
            ppl = float(w[np.unique(np.concatenate([covered_nodes(c, mode, t) for c in cs]))].sum())
            out[s] = {"status": "付いた", "routes": len(cs), "people": round(ppl), "buses": sum(c.buses for c in cs),
                      "text": f"路線 {len(cs)} 本・{sum(c.buses for c in cs)} 台で、バスが遠い人 {ppl:,.0f} 人を新たにカバー"}
            continue
        rec = lg.loc[s] if s in lg.index else None
        if rec is not None and rec["reason_none"] == "no_road":
            out[s] = {"status": "付かない", "code": "no_road",
                      "text": f"駅から {rules.station_snap_m:.0f} m 以内に、バスが通れる道（幅 5.5 m 以上）が無い"}
            continue
        cs = by.get(s, [])
        if not cs:
            out[s] = {"status": "付かない", "code": "no_target",
                      "text": f"片道 {rules.one_way_km:.0f} km 以内に、バスが遠い人のいる行き先が無い（駅のまわりは既存のバス停が近い）"}
            continue
        feas = [c for c in cs if _feasible(c, rules)]
        if not feas:
            n_ov = sum(c.overlap > rules.max_overlap for c in cs)
            n_bat = sum(not c.battery_ok for c in cs)
            out[s] = {"status": "付かない", "code": "constraints",
                      "text": f"候補 {len(cs)} 本がすべて制約に当たる（既存系統と 70% 超の重なり {n_ov} 本、電池 {n_bat} 本）"}
            continue
        ppb = max(float(w[covered_nodes(c, mode, t)].sum()) / c.buses for c in feas)
        if ppb <= 0:
            out[s] = {"status": "付かない", "code": "no_people",
                      "text": "候補の路線の停留所から歩ける範囲に、まだバスが遠い人がいない（他の駅の路線でカバー済みを含む）"}
            continue
        out[s] = {"status": "付かない", "code": "budget", "best_per_bus": round(ppb), "cutoff_per_bus": round(cutoff),
                  "text": f"{fleet} 台の枠では他の駅の路線が優先（この駅の最良は 1 台あたり {ppb:,.0f} 人、"
                          f"採用された路線のいちばん少ないものは 1 台あたり {cutoff:,.0f} 人）"}
    return out


def narrow_summary(scen, pools, routes) -> dict:
    """道路幅の不確実性: 3〜5.5 m の道も使える（小型 EV）版との差。"""
    base = scen.get("base|50|300|flat")
    small = scen.get("small_ev|50|300|flat")
    if base is None or small is None:
        return {"routes": []}
    rows = []
    for rid in [f"small_ev-{c}" for c in small["chosen_cid"]]:
        r = routes[rid]
        if r["narrow_m"] > 0:
            rows.append({"route": rid, "station": r["station_name"], "kind": r["kind"], "narrow_m": r["narrow_m"],
                         "cycle_km": r["cycle_km"], "people_solo": r["people"]["small_ev|50|300|flat"]["solo"]})
    return {"base_covered": round(base["covered"]), "small_ev_covered": round(small["covered"]),
            "diff": round(small["covered"] - base["covered"]), "n_routes_narrow": len(rows),
            "narrow_m_total": round(sum(r["narrow_m"] for r in rows)),
            "people_on_narrow_routes": round(sum(r["people_solo"] for r in rows)), "routes": rows}


# ---------------------------------------------------------------- v2: 需要と EV 運行

def _hhmm(m: float) -> str:
    m = int(round(m))
    return f"{m // 60:02d}:{m % 60:02d}"


def run_ops(scen: dict, pools: dict, rules, P: dict, dem) -> dict:
    """主な案（base・300 m・平地、30/50/100 台）の路線を 1 台ずつ計算し、表を results/jp に書く。返り値はデモ用。"""
    from . import jp_demand as DM
    from . import jp_ops as O
    from .jp_plan import RESULTS, vehicle
    from .jp_plan import _ops_rules
    o = _ops_rules(rules)
    v_of = {"base": vehicle("base"), "small_ev": vehicle("small_ev")}
    cands, _ = pools["base"]
    st = P["st"]
    tt_rows, ev_rows, bus_rows, st_rows, dep_rows, chk_rows = [], [], [], [], [], []
    out = {}
    for f in rules.fleets:
        key = f"base|{f}|{int(rules.walk_m)}|flat"
        r = scen[key]
        chosen = [cands[c] for c in r["chosen_cid"]]
        rid_mid, rid_high = r["riders"]["mid"], r["riders"]["high"]
        by_st: dict[int, list] = {}
        for c in chosen:
            daily = rid_mid[c.cid]["shift"] + rid_mid[c.cid]["induced"]
            daily_h = rid_high[c.cid]["shift"] + rid_high[c.cid]["induced"]
            a, b = DM.directional(daily)
            ah, bh = DM.directional(daily_h)
            by_st.setdefault(c.station, []).append({
                "rid": f"base-{c.cid}", "cid": c.cid, "station": c.station, "variant": "base", "run_min": c.run_min,
                "far_turn_min": rules.far_turn_min if c.kind == "往復" else 0.0, "layover_min": c.layover_min,
                "drive_kwh": c.drive_kwh, "depot_kwh": c.depot_kwh, "to_st": a, "from_st": b, "to_high": ah,
                "from_high": bh, "buses_hint": c.buses, "daily": daily, "daily_high": daily_h, "cycle_km": c.cycle_km,
                "depot_km": c.depot_km})
        routes, stations, total_buses = {}, {}, 0
        depot_acc: dict[str, dict] = {}
        for s, rs in by_st.items():
            res = O.simulate_station(rs, v_of, o)
            info = {x["rid"]: x for x in rs}
            all_ev = []
            for ro in res:
                x = info[ro.rid]
                v = v_of["base"]
                plan = ro.plan
                total_buses += ro.buses
                e_cyc = ro.cycle_kwh[ro.worst_season]
                dep_e = x["depot_kwh"][ro.worst_season]
                traces = [O.soc_trace(plan, b, ro.run_min, e_cyc, v.battery_kwh * o.battery_aging, o.soc_floor, dep_e)
                          for b in range(ro.buses)]
                deps = sorted(plan.departures, key=lambda d: d[1])
                for n_, (b, t) in enumerate(deps):
                    tt_rows.append({"fleet": f, "route": ro.rid, "station": st.loc[s, "name"], "trip": n_ + 1,
                                    "bus": b + 1, "depart_station": _hhmm(t), "back_at_station": _hhmm(t + ro.run_min),
                                    "next_ready": _hhmm(t + ro.cycle_min)})
                for e in plan.charge_events:
                    all_ev.append((e.start_min, e.end_min))
                    ev_rows.append({"fleet": f, "route": ro.rid, "station": st.loc[s, "name"], "bus": e.bus + 1,
                                    "start": _hhmm(e.start_min), "end": _hhmm(e.end_min),
                                    "minutes": round(e.end_min - e.start_min, 1), "kwh": round(e.km_added, 1),
                                    "soc_before_pct": round(100 * (o.soc_floor + e.km_before / v.battery_kwh), 1),
                                    "soc_after_pct": round(100 * (o.soc_floor + e.km_after / v.battery_kwh), 1),
                                    "kind": "折り返し" if e.kind == "layover" else "休む間"})
                night = []
                for b in range(ro.buses):
                    trips = sum(1 for bb, _ in plan.departures if bb == b)
                    end = plan.bus_end_km[b] if plan.bus_end_km else 0.0
                    need = v.battery_kwh * (1 - o.soc_floor) - end
                    night.append(need)
                    bus_rows.append({"fleet": f, "route": ro.rid, "station": st.loc[s, "name"], "bus": b + 1,
                                     "trips": trips, "km": round(trips * x["cycle_km"] + x["depot_km"], 1),
                                     "season": ro.worst_season,
                                     "kwh_used": round(trips * e_cyc + dep_e, 1),
                                     "kwh_charged_day": round(sum(e.km_added for e in plan.charge_events if e.bus == b), 1),
                                     "min_soc_pct": round(100 * (o.soc_floor + plan.bus_min_km_left[b] / v.battery_kwh), 1),
                                     "end_soc_pct": round(100 * (o.soc_floor + end / v.battery_kwh), 1),
                                     "night_kwh": round(need, 1), "night_hours": round(need / o.depot_kw, 2)})
                dn = P["depot_name"][s]
                d = depot_acc.setdefault(dn, {"depot": dn, "buses": 0, "kwh": 0.0, "max_hours": 0.0, "routes": []})
                d["buses"] += ro.buses
                d["kwh"] += sum(night)
                d["max_hours"] = max(d["max_hours"], max(night) / o.depot_kw)
                d["routes"].append(ro.rid)
                peak_load = float(np.max(ro.load_mid))
                routes[ro.rid] = {
                    "buses": ro.buses, "layover_min": ro.layover_min, "cycle_min": round(ro.cycle_min, 1),
                    "cycle_kwh": {k: round(vv, 1) for k, vv in ro.cycle_kwh.items()}, "worst_season": ro.worst_season,
                    "min_soc": {k: round(100 * vv, 1) for k, vv in ro.season_min_soc.items()}, "fixes": ro.fixes,
                    "need_by_hour": ro.band_need.tolist(), "buses_by_hour": [b.buses for b in plan.bands],
                    "load_mid": [round(float(x), 3) for x in ro.load_mid],
                    "load_high": [round(float(x), 3) for x in ro.load_high],
                    "to_station": [round(float(x), 1) for x in x["to_st"]],
                    "from_station": [round(float(x), 1) for x in x["from_st"]],
                    "daily_mid": round(x["daily"]), "daily_high": round(x["daily_high"]),
                    "departures": [[int(b) + 1, round(t, 1)] for b, t in deps],
                    "charges": [[e.bus + 1, round(e.start_min, 1), round(e.end_min, 1), round(e.km_added, 1),
                                 e.kind] for e in plan.charge_events],
                    "soc": traces, "run_min": round(ro.run_min, 1), "climb_m": round(cands[x["cid"]].climb_m),
                    "night_kwh": [round(n, 1) for n in night]}
                ok_soc = min(ro.season_min_soc.values()) >= o.soc_floor - 1e-9
                reduced = sum(b.buses for b in plan.bands) < ro.band_need.sum()
                for name, val, lim, unit, ok, note in (
                    ("需要（1日の利用者・中央）", round(x["daily"]), None, "人/日", True,
                     f"低い〜高いケース: {round(r['riders']['low'][x['cid']]['shift'] + r['riders']['low'][x['cid']]['induced'])}"
                     f"〜{round(x['daily_high'])} 人/日"),
                    ("混雑（最も混む便の乗車率・中央）", round(peak_load, 3), 1.0, "定員に対する割合", peak_load <= 1.0,
                     f"高いケースでは {float(np.max(ro.load_high)):.2f}"),
                    ("電池残量（1日の最小 SOC）", round(100 * min(ro.season_min_soc.values()), 1), round(100 * o.soc_floor),
                     "%", ok_soc, "春秋・夏・冬の最小。坂・回生・冷暖房込み"),
                    ("本数を減らさずに走れる", int(sum(b.buses for b in plan.bands)), int(ro.band_need.sum()), "台×時間帯",
                     not reduced, "電池のために本数を減らした時間帯があれば ×"),
                    ("夜の充電が間に合う", round(max(night) / o.depot_kw, 2), o.night_h, "時間", max(night) / o.depot_kw <= o.night_h,
                     f"車庫の普通充電 {o.depot_kw:.0f} kW"),
                ):
                    chk_rows.append({"scenario": key, "route": ro.rid, "station": st.loc[s, "name"], "constraint": name,
                                     "value": val, "limit": lim, "unit": unit, "ok": bool(ok), "note": note})
            conc = O.concurrency(all_ev, 300.0, 23 * 60.0, 1.0)
            peak = int(conc.max()) if len(conc) else 0
            kwh = sum(e[3] for rid in [x["rid"] for x in rs] for e in routes[rid]["charges"])
            stations[int(s)] = {"name": st.loc[s, "name"], "peak_chargers": peak, "peak_kw": peak * o.charger_kw,
                                "kwh_day": round(kwh, 1), "routes": [x["rid"] for x in rs],
                                "conc_5min": [int(conc[i:i + 5].max()) for i in range(0, len(conc), 5)]}
            st_rows.append({"fleet": f, "station": st.loc[s, "name"], "routes": len(rs), "peak_chargers": peak,
                            "peak_kw": peak * o.charger_kw, "kwh_day": round(kwh, 1), "limit_chargers": o.max_chargers,
                            "ok": peak <= o.max_chargers})
            chk_rows.append({"scenario": key, "route": "（駅）", "station": st.loc[s, "name"],
                             "constraint": "駅の充電器の同時使用（1日の最大）", "value": peak, "limit": o.max_chargers,
                             "unit": "基", "ok": peak <= o.max_chargers, "note": f"ピーク電力 {peak * o.charger_kw:.0f} kW"})
        depots = []
        for d in depot_acc.values():
            row = {"fleet": f, "depot": d["depot"], "buses": d["buses"], "night_kwh": round(d["kwh"], 1),
                   "avg_kw_7h": round(d["kwh"] / o.night_h, 1), "peak_kw_all_at_once": d["buses"] * o.depot_kw,
                   "max_hours": round(d["max_hours"], 2), "ok": d["max_hours"] <= o.night_h}
            dep_rows.append(row)
            depots.append(row)
        chk_rows.append({"scenario": key, "route": "（案全体）", "station": "", "constraint": "台数の合計（1台ずつ計算した後）",
                         "value": total_buses, "limit": f, "unit": "台", "ok": total_buses <= f,
                         "note": "整数計画の台数に、電池のために足した予備の台を加えたもの"})
        out[f] = {"key": key, "routes": routes, "stations": stations, "depots": depots, "total_buses": total_buses,
                  "riders_mid": round(sum(x["shift"] + x["induced"] for x in rid_mid.values())),
                  "riders_low": round(sum(x["shift"] + x["induced"] for x in r["riders"]["low"].values())),
                  "riders_high": round(sum(x["shift"] + x["induced"] for x in rid_high.values())),
                  "induced_mid": round(sum(x["induced"] for x in rid_mid.values())),
                  "station_peak_kw_max": max((x["peak_kw"] for x in stations.values()), default=0),
                  "depot_night_kwh": round(sum(d["night_kwh"] for d in depots), 1),
                  "min_soc_pct": min((min(rr["min_soc"].values()) for rr in routes.values()), default=None),
                  "max_load_mid": max((max(rr["load_mid"]) for rr in routes.values()), default=None),
                  "max_load_high": max((max(rr["load_high"]) for rr in routes.values()), default=None),
                  "fixes": sum(len(rr["fixes"]) for rr in routes.values())}
        print(f"運行 {f} 台の案: 1台ずつ計算後 {total_buses} 台、利用者（中央）{out[f]['riders_mid']:,} 人/日、"
              f"最小 SOC {out[f]['min_soc_pct']}%、最も混む便 {out[f]['max_load_mid']:.2f}、直した所 {out[f]['fixes']}")
    pd.DataFrame(tt_rows).to_csv(RESULTS / "timetable.csv", index=False)
    pd.DataFrame(ev_rows).to_csv(RESULTS / "charge_events.csv", index=False)
    pd.DataFrame(bus_rows).to_csv(RESULTS / "bus_day.csv", index=False)
    pd.DataFrame(st_rows).to_csv(RESULTS / "station_power.csv", index=False)
    pd.DataFrame(dep_rows).to_csv(RESULTS / "depot_night.csv", index=False)
    out["checks"] = chk_rows
    return out


def _demand_payload(dem) -> dict:
    from . import jp_demand as DM
    return {"fit": dem.fit, "check": dem.check, "hours": DM.HOURS.tolist(),
            "hourly_share": [round(float(x), 4) for x in DM.hourly_share()],
            "dir_to_station": DM.DIR_TO_STATION.tolist(), "band_km": DM.BAND_KM.tolist(),
            "bus_share": DM.BUS_SHARE.tolist(), "walk_share": DM.WALK_SHARE.tolist(),
            "gen_rate": {k: round(v, 3) for k, v in DM.GEN_RATE.items()}, "gen_total_text": round(DM.GEN_TOTAL_TEXT, 3),
            "home_share": DM.HOME_SHARE, "rate_cap": DM.RATE_CAP,
            "cases": [{"name": c.name, "lam_q": c.lam_q, "k_bus": c.k_bus, "w_walk": c.tag.w_walk, "w_wait": c.tag.w_wait,
                       "w_ivt": c.tag.w_ivt, "boarding_min": c.tag.boarding_min, "lam": round(dem.lam[c.name])}
                      for c in DM.CASES],
            "refs": [{"name": n, "url": u} for n, u in (DM.PT_YOKOHAMA, DM.MLIT_TERMINAL, DM.KANAGAWA_PT)]}


def _demand_routes_csv(scen, pools, st, RESULTS) -> None:
    from . import jp_demand as DM
    rows = []
    for key, r in scen.items():
        if "riders" not in r:
            continue
        variant = key.split("|")[0]
        cands, _ = pools[variant]
        for cid in r["chosen_cid"]:
            c = cands[cid]
            row = {"scenario": key, "route": f"{variant}-{cid}", "station": st.loc[c.station, "name"], "kind": c.kind,
                   "cycle_km": round(c.cycle_km, 2), "buses": c.buses}
            for cs in DM.CASES:
                x = r["riders"][cs.name][cid]
                row[f"shift_{cs.name}"] = round(x["shift"], 1)
                row[f"induced_{cs.name}"] = round(x["induced"], 1)
                row[f"total_{cs.name}"] = round(x["shift"] + x["induced"], 1)
                row[f"other_{cs.name}"] = round(x.get("other", 0.0), 1)     # うち、いちばん近い駅が別の駅の人
            a, b = DM.directional(row["total_mid"])
            row["peak_to_station_per_h_mid"] = round(float(a.max()), 1)
            row["peak_from_station_per_h_mid"] = round(float(b.max()), 1)
            rows.append(row)
    pd.DataFrame(rows).to_csv(RESULTS / "demand_routes.csv", index=False)
