"""横浜市の定義の「交通空白」と、路線ごとのカバーの内訳。

横浜市の地域公共交通導入支援補助金は、鉄道駅から 800 m 以内か、バス停から 300 m 以内（道のり、坂を考える）を
公共交通の圏域とする。v3 の far_300 はバス停だけを見ているので、駅からの道のりを足して数え直す。

  python -m tsh.jp_coverage   （PYTHONPATH=src。v3 と同じ前処理のキャッシュを使う）
  → results/jp/blank_city.json、results/jp/route_people.csv
"""
from __future__ import annotations

import json
import sys

import numpy as np
import pandas as pd

from . import jp_access as A
from . import jp_data as D

STATION_M = 800.0
STOP_M = 300.0
TRADEOFF_EPS_OUT = (1.0, 0.98, 0.95, 0.9, 0.85, 0.8)
BLANK_PLAN = "blank|50|300|flat"       # 市の定義の交通空白の人を最大にカバーする 50 台の案


def station_dist(walk: A.WalkNet, st: pd.DataFrame) -> dict:
    """駅からの道のり（平地・坂あり）。駅の点はバス停と同じく歩く網のいちばん近い節点に寄せる
    （駅は寄せの距離で落とさない。駅前の広場などで網から離れることがあるため）。"""
    x, y = A.stops_xy(st)
    j, _ = walk.snap(x, y)
    return {"flat": A.dist_from_sources(walk.matrix(False), j, both=False),
            "slope": A.dist_from_sources(walk.matrix(True), j, both=True)}


def blank_mask(d_stop: np.ndarray, d_station: np.ndarray, stop_m: float = STOP_M,
               station_m: float = STATION_M) -> np.ndarray:
    """横浜市の定義の交通空白: バス停から stop_m を超え、かつ駅から station_m を超える。"""
    return (d_stop > stop_m) & (d_station > station_m)


def marginal_people(sets: list[np.ndarray], *weights: np.ndarray) -> list[tuple]:
    """路線を順に足したときの、その路線で新たにカバーする人（デモと同じ数え方）。weights ごとの合計を返す。"""
    seen: set[int] = set()
    out = []
    for k in sets:
        new = np.array([i for i in np.unique(k) if int(i) not in seen], int)
        seen.update(int(i) for i in new)
        out.append(tuple(float(w[new].sum()) for w in weights))
    return out


def node_age_share(mesh: pd.DataFrame, mesh_of: np.ndarray) -> tuple[np.ndarray, np.ndarray] | None:
    """節点ごとの 65 歳以上・75 歳以上の割合（節点のメッシュの割合。メッシュの無い節点は全市の割合）。"""
    if not {"age65p", "age75p"} <= set(mesh.columns):
        return None
    p = mesh["pop"].to_numpy(float)
    s65 = np.divide(mesh["age65p"].to_numpy(float), p, out=np.zeros_like(p), where=p > 0)
    s75 = np.divide(mesh["age75p"].to_numpy(float), p, out=np.zeros_like(p), where=p > 0)
    c65, c75 = mesh["age65p"].sum() / p.sum(), mesh["age75p"].sum() / p.sum()
    ok = mesh_of >= 0
    a65 = np.where(ok, s65[np.maximum(mesh_of, 0)], c65)
    a75 = np.where(ok, s75[np.maximum(mesh_of, 0)], c75)
    return a65, a75


def _load_plan_module():
    from . import jp_plan as P
    # 前処理のキャッシュは python -m tsh.jp_plan で作ったので、クラスが __main__ の名前で保存されている
    main = sys.modules["__main__"]
    for k in ("DriveNet", "Candidate", "Rules"):
        if not hasattr(main, k):
            setattr(main, k, getattr(P, k))
    return P


def run() -> dict:
    from . import jp_demand as DM
    P = _load_plan_module()
    rules = P.Rules()
    prep = P.prepare(rules)
    walk, pop, st, stops, acc = prep["walk"], prep["pop"], prep["st"], prep["stops"], prep["acc"]
    ds = station_dist(walk, st)
    freq, _ = D.stop_frequency(stops)
    d_freq = A.access_flat(walk, stops[~(freq < D.FREQ_MIN)])
    stop_d = {"flat": acc["flat"], "slope": acc["slope"], "freq": d_freq}
    st_d = {"flat": ds["flat"], "slope": ds["slope"], "freq": ds["flat"]}
    total = float(pop.sum())
    counts = {}
    for m in ("flat", "slope", "freq"):
        b = blank_mask(stop_d[m], st_d[m])
        counts[m] = {"people": round(float(pop[b].sum())), "share": round(float(pop[b].sum()) / total, 4)}
    far300 = acc["flat"] > STOP_M
    near_st = far300 & (ds["flat"] <= STATION_M)
    blank = {
        "definition": "バス停から道のりで 300 m を超え、かつ鉄道駅（S12 の 139 駅）から道のりで 800 m を超える人"
                      "（横浜市 地域公共交通導入支援補助金の公共交通圏域の外）",
        "method": "v3 と同じ歩く網（N13）・250 m メッシュの人口を節点に配ったもの・バス停（P11 と GTFS、デマンドだけの停留所を除く）。"
                  "駅の点は歩く網のいちばん近い節点に寄せた。flat は平地の道のり、slope は坂で長くした道のり（行きと帰りの遠い方）、"
                  "freq は平日 7〜9 時に 1 時間 2 本以上のバス停（本数が分からない停留所は数える）と平地の道のり。",
        "population": round(total),
        "blank_city": counts,
        "far300_flat": round(float(pop[far300].sum())),
        "far300_flat_within_800m_of_station": round(float(pop[near_st].sum())),
        "far300_flat_beyond_800m_of_station": round(float(pop[far300 & ~near_st].sum())),
    }
    (P.RESULTS / "blank_city.json").write_text(json.dumps(blank, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(blank, ensure_ascii=False))

    # 路線ごとの内訳
    mats = P._mats(walk)
    dem = DM.build(walk, mats, st, prep["mesh"], pop, prep["mesh_of"])
    cands, _ = prep["pools"]["base"]
    far_mask = {"flat": far300}
    v = P.vehicle("base")
    for c in cands:                     # jp_plan.run と同じ順番（電力 → 運行 → 利用者と台数）
        P.energy(c, prep["drive"], prep["drive_z"], v)
        P.operations(c, rules, float(prep["depot_km"][c.station]), v)
    P.add_riders(cands, dem, far_mask, rules, "base")
    feas = [c for c in cands if P._feasible(c, rules)]
    w = pop * far300
    wb = w * (ds["flat"] > STATION_M)
    age = node_age_share(prep["mesh"], prep["mesh_of"])
    summ = json.loads((P.RESULTS / "summary.json").read_text(encoding="utf-8"))
    plans = [("base|50|300|flat", None, [int(r.split("-")[1]) for r in summ["scenarios"]["base|50|300|flat"]["routes"]])]
    c_star = summ["scenarios"]["base|50|300|flat"].get("stage1_covered", summ["scenarios"]["base|50|300|flat"]["covered"])
    for eps in TRADEOFF_EPS_OUT:
        r = P.solve(feas, w, "flat", rules.walk_m, 50, rules, ("flat", "mid"), "ride",
                    min_cover=eps * c_star * (rules.second_stage_keep if eps == 1.0 else 1.0))
        plans.append((f"tradeoff|eps={eps}", eps, [feas[i].cid for i in r["chosen"]]))
    # 市の定義の交通空白（バス停から 300 m 超かつ駅から 800 m 超）の人を最大にカバーする案（2 段目で利用者を最大に）。
    # 主な案（base|50|300|flat）はバス停から 300 m 超の人を数えるので、駅の近くに住んで駅まで歩ける人も多く含む。
    rb = P.solve(feas, wb, "flat", rules.walk_m, 50, rules, ("flat", "mid"), "cover", stage2_ride=True)
    plans.append((BLANK_PLAN, None, [feas[i].cid for i in rb["chosen"]]))
    blank_plan_info = {"covered_city_blank_solver": round(float(rb["covered"])), "routes": len(rb["chosen"]),
                       "buses": int(rb["buses_used"]), "gap": rb["gap"], "stage": rb["stage"]}
    by_cid = {c.cid: c for c in cands}
    # 1 日の走行距離（全車、回送を含む）は、時刻表を作った 50 台の案だけ bus_day.csv にある
    bd = pd.read_csv(P.RESULTS / "bus_day.csv")
    bd = bd[(bd["fleet"] == 50) & (bd["season"] == bd["season"].iloc[0])]
    daily_km = {("base|50|300|flat", r): round(float(k), 1) for r, k in bd.groupby("route")["km"].sum().items()}
    rows = []
    for key, eps, cids in plans:
        chosen = [by_cid[i] for i in cids]
        rid = {cs.name: P.plan_riders(chosen, ("flat", cs.name)) for cs in DM.CASES}
        sets = [P.covered_nodes(c, "flat", rules.walk_m) for c in chosen]
        ws = [w, wb] + ([w * age[0], w * age[1]] if age else [])
        marg = marginal_people(sets, *ws)
        for c, m, kk in zip(chosen, marg, sets, strict=True):
            kk = kk[w[kk] > 0]
            same = float(w[kk][dem.station[kk] == c.station].sum()) / max(float(w[kk].sum()), 1e-9)
            rows.append({"plan": key, "eps": eps, "route": f"base-{c.cid}", "station": st["name"].iloc[c.station],
                         "covered_same_station_share": round(same, 3),    # カバーした人のうち、いちばん近い駅がこの路線の駅の人の割合
                         "kind": c.kind, "buses": c.buses, "cycle_km": round(c.cycle_km, 2),
                         "daily_km": daily_km.get((key, f"base-{c.cid}")),
                         **{f"riders_{k}": round(v[c.cid]["shift"] + v[c.cid]["induced"], 1) for k, v in rid.items()},
                         "riders_mid_other": round(rid["mid"][c.cid].get("other", 0.0), 1),
                         "covered": round(m[0]), "covered_city_blank": round(m[1]),
                         "covered_65p": round(m[2]) if age else None, "covered_75p": round(m[3]) if age else None})
    df = pd.DataFrame(rows)
    df.to_csv(P.RESULTS / "route_people.csv", index=False)
    # tradeoff.csv・summary.json と合うか
    tr = pd.read_csv(P.RESULTS / "tradeoff.csv").set_index("eps")
    sums = df.groupby("plan")[["covered", "covered_city_blank", "covered_65p", "covered_75p", "riders_mid"]].sum()
    check = {}
    for key, eps, _ in plans:
        if key == BLANK_PLAN:
            check[key] = {"covered_city_blank": int(sums.loc[key, "covered_city_blank"]),
                          "ref_covered_city_blank": blank_plan_info["covered_city_blank_solver"],
                          "riders_mid": round(float(sums.loc[key, "riders_mid"])), **blank_plan_info}
            continue
        ref_cov = tr.loc[eps, "covered"] if eps is not None else summ["scenarios"][key]["covered"]
        ref_mid = tr.loc[eps, "riders_mid"] if eps is not None else None
        check[key] = {"covered": int(sums.loc[key, "covered"]), "ref_covered": round(float(ref_cov)),
                      "riders_mid": round(float(sums.loc[key, "riders_mid"])),
                      "ref_riders_mid": None if ref_mid is None else int(ref_mid)}
    (P.RESULTS / "route_people_check.json").write_text(json.dumps(check, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(check, ensure_ascii=False, indent=1))
    print(sums.round())
    return {"blank": blank, "check": check}


if __name__ == "__main__":
    run()
