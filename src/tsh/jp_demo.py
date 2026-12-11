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
          area, wards) -> None:
    from .jp_plan import RESULTS, DOCS, checks, covered_nodes
    DOCS.mkdir(parents=True, exist_ok=True)
    # メッシュごとのバスが遠い人
    m = len(mesh)
    ok = mesh_of >= 0
    agg = {}
    for mode, dist in (("flat", d_flat), ("slope", d_slope)):
        for t in (rules.walk_m, rules.walk_m_compare):
            v = np.zeros(m)
            sel = ok & (dist > t)
            np.add.at(v, mesh_of[sel], pop[sel])
            agg[f"{int(t)}_{mode}"] = v
    # 節点のないメッシュの人口は最寄りの節点に配ったので、上の集計から漏れる分は「メッシュの人口 − 節点の和」で見せない
    meshes = [[round(r.w, 6), round(r.s, 6), round(r.e, 6), round(r.n, 6), int(round(r.pop))] +
              [int(round(agg[k][i])) for k in ("300_flat", "300_slope", "400_flat", "400_slope")]
              for i, r in enumerate(mesh.itertuples())]
    # 路線（どれかの案で選ばれたもの）
    routes = {}
    station_rows = []
    check_rows = []
    scen_out = {}
    for key, r in scen.items():
        variant, f, t, mode = key.split("|")
        cands, log = pools[variant]
        dist = d_flat if mode == "flat" else d_slope
        w = pop * (dist > float(t))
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
        scen_out[key] = {"routes": ids, "covered": round(r["covered"]), "upper_bound": round(r["upper_bound"]),
                         "gap": r["gap"], "buses_used": r["buses_used"], "stage": r["stage"],
                         "stage1_covered": round(r.get("stage1_covered", r["covered"])),
                         "far_people": round(float(w.sum())), "status": r["status"], "solve_s": r["solve_s"],
                         "n_candidates": r["n_candidates"]}
        # 駅ごとの理由
        reasons = station_reasons(st, cands, log, chosen, w, mode, float(t), int(f), rules)
        for s_, txt in reasons.items():
            station_rows.append({"scenario": key, "station": st.loc[s_, "name"], **txt})
        scen_out[key]["reasons"] = {int(s_): txt for s_, txt in reasons.items()}
    checks_df = pd.DataFrame(check_rows)
    checks_df.to_csv(RESULTS / "route_checks.csv", index=False)
    pd.DataFrame(station_rows).to_csv(RESULTS / "station_reasons.csv", index=False)
    narrow = narrow_summary(scen, pools, routes)
    pd.DataFrame(narrow["routes"]).to_csv(RESULTS / "narrow_roads.csv", index=False)
    summary = {**{k: v for k, v in result.items()}, "scenarios": {k: {kk: vv for kk, vv in v.items() if kk != "reasons"}
                                                                for k, v in scen_out.items()},
               "narrow": {k: v for k, v in narrow.items() if k != "routes"},
               "checks_all_ok": bool(checks_df["ok"].all()), "n_check_rows": len(checks_df)}
    (RESULTS / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=1, default=_np), encoding="utf-8")
    data = {
        "summary": summary,
        "sources": [{"key": k, "name": n, "url": u, "time": t, "license": li} for k, n, u, t, li in D.SOURCES],
        "odpt_note": ODPT_NOTE,
        "odpt_used": False,
        "wards": [{"name": r.ward, "geom": _simplify(r.geometry)} for r in wards.itertuples()],
        "stations": [{"i": i, "name": r.name, "lines": r.lines, "lon": round(r.lon, 6), "lat": round(r.lat, 6),
                      "riders": int(r.riders), "year": None if pd.isna(r.riders_year) else int(r.riders_year)}
                     for i, r in st.iterrows()],
        "bus_stops": [[round(x, 5), round(y, 5)] for x, y in zip(stops["lon"], stops["lat"], strict=True)],
        "meshes": meshes,
        "routes": routes,
        "scenarios": scen_out,
        "sensitivity": sens.to_dict("records"),
        "checks": check_rows,
        "narrow": narrow,
    }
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
