"""問題4: 路線の候補を増やす方法（実験。どれも tsh.p4_plan.Strategy の既定オフのフラグ）。

整数計画（tsh.p4_plan._select_ilp）は「用意した候補の中では最適」なので、伸びしろは候補の作り方にある。
今の候補は 駅 → 行き先（既存のバス停から遠く人の多いところの近くの交差点）の最短経路の往復と、少しの循環。
ここでは、制約（使ってよい道・一方通行・各脚 ≤ 7 km・帰りは別の最短経路で ≤ 7 km・既存の 1 系統と 70% 以下・
駅の 300 m 以内から出発）を守ったまま、次の候補を足す。制約の確認は今と同じ tsh.p4_plan._route_info が行う。

  a. 行き先の数を増やす（Strategy.n_targets、target_spacing_m）
  b. 経由地を 1 つ入れた往復（via_round_trips）: 駅 → 経由地 v → 行き先 t。v も t も「人の多い未カバーの
     ところ」の近くの交差点。行きは ≤ 7 km、t までの最短の道のりの max_detour 倍以下、同じ交差点を 2 回通らない
     （行って戻る U ターンを作らない）。帰りは t → 駅の最短経路
  c. 未カバーの人を重みにした最短経路（weighted_round_trips）: 道のコストを 長さ × (1 − α × u_e) にする。
     u_e は道の中点から 400 m 以内の未カバーの人を、道の 95 パーセンタイルで割って 0〜1 にしたもの
     （edge_unserved）。α < 1 なのでコストは正。本当の長さ ≤ 7 km の行きだけ使う
  d. 循環の形を増やす（Strategy.loop_targets、loop_pairs）

使い方（重いので heavy.py 経由で 1 つずつ）:
  python C:/Users/shoko/dev/tsh-wt/heavy.py <python> -m tsh.p4_candidates run <方法の名前 ...>
  python -m tsh.p4_candidates summary          # results/p4/candidates/*.json を summary.json にまとめる
  python C:/Users/shoko/dev/tsh-wt/heavy.py <python> -m tsh.p4_candidates best <方法の名前>
      # その方法の成果物を results/p4 と docs/p4/data.json に書き出す
"""
from __future__ import annotations

import json
import sys
import time

import networkx as nx
import numpy as np
import pandas as pd
from scipy.spatial import cKDTree

from . import common as C
from . import p4_routes as R

OUT = C.RESULTS / "p4" / "candidates"
VIA_MAX_DETOUR = 1.6     # 経由地を通る行きの道のり ÷ 行き先までの最短の道のり の上限
VIA_MIN_M = 500.0        # 経由地は駅から 500 m 以上先（駅のすぐ近くを経由しても違う路線にならない）
EDGE_QUANTILE = 0.95     # 道の未カバーの人を 0〜1 にするときの分母（未カバーの人がいる道の 95 パーセンタイル）

# 本番（main fa1a34d、results/p4/feeder_summary.json）の数字。比べるため
PRODUCTION = {"candidates": 1817, "people_newly_served": 731121, "routes": 91, "stations_with_routes": 53,
              "mean_wait_min": 5.82, "mean_wait_riders_min": 3.69, "mean_wait_newly_served_min": 6.21,
              "departures_per_weekday": 7833, "chargers_total": 118, "min_km_left_incl_depot": 26.6,
              "riders_daily_total_mid": 18433}


# ---- 候補の作り方（純粋な関数。網と節点の番号だけを使う） ----

def simple_path(path: list) -> bool:
    """同じ交差点を 2 回通らない道筋か（行って同じ道を戻る U ターンを含まない）。"""
    return len(set(path)) == len(path)


def via_round_trips(g: nx.Graph, origin, targets: list, max_m: float = R.MAX_M, min_m: float = R.MIN_M,
                    max_detour: float = VIA_MAX_DETOUR, max_pairs: int = 60,
                    via_min_m: float = VIA_MIN_M) -> list[tuple[list, list]]:
    """経由地を 1 つ入れた往復の (行き, 帰り)。行き = 駅 → v の最短 + v → t の最短（min_m〜max_m、
    t までの最短の max_detour 倍以下、同じ交差点を 2 回通らない、t への最短経路そのものではない）。
    帰り = t → 駅の最短経路（≤ max_m）。targets は人の多い順に並んでいる前提で、組を max_pairs 組まで作る。"""
    d0, p0 = nx.single_source_dijkstra(g, origin, cutoff=max_m, weight="length")
    bd, bp = R.back_dist(g, origin, max_m)
    ts = [t for t in targets if t in d0 and t in bd and t != origin]
    legs: dict = {}
    out: list[tuple[list, list]] = []
    for v in ts:
        if d0[v] < via_min_m:
            continue
        for t in ts:
            if len(out) >= max_pairs:
                return out
            if t == v or d0[v] >= d0[t]:
                continue
            if v not in legs:
                legs[v] = nx.single_source_dijkstra(g, v, cutoff=max_m - d0[v], weight="length")
            dv, pv = legs[v]
            if t not in dv:
                continue
            total = d0[v] + dv[t]
            if not (min_m <= total <= max_m) or total > max_detour * d0[t]:
                continue
            path = p0[v] + pv[t][1:]
            if path == p0[t] or not simple_path(path):
                continue
            out.append((path, bp[t]))
    return out


def normalize_scores(scores: np.ndarray, quantile: float = EDGE_QUANTILE) -> np.ndarray:
    """0 以上の値を、正の値の quantile 分位で割って 0〜1 に切る（正の値が無ければすべて 0）。"""
    s = np.asarray(scores, float)
    pos = s[s > 0]
    if not len(pos):
        return np.zeros_like(s)
    q = float(np.quantile(pos, quantile))
    return np.clip(s / max(q, 1e-9), 0.0, 1.0)


def edge_unserved(g: nx.Graph, xy: dict, pop: pd.DataFrame, radius_m: float = R.WALK_M,
                  chunk: int = 20000) -> dict:
    """道 (a, b) → 中点から radius_m 以内の未カバーの人（served でない人）を 0〜1 にした値。"""
    un = pop[~pop.served.to_numpy()]
    edges = list(g.edges())
    if un.empty or not edges:
        return {e: 0.0 for e in edges}
    tree = cKDTree(np.c_[un.x.to_numpy(), un.y.to_numpy()])
    w = un["pop"].to_numpy(float)
    mid = np.array([(np.asarray(xy[a]) + np.asarray(xy[b])) / 2 for a, b in edges])
    s = np.zeros(len(edges))
    for k in range(0, len(edges), chunk):
        idx = tree.query_ball_point(mid[k:k + chunk], r=radius_m)
        s[k:k + chunk] = [w[ix].sum() if ix else 0.0 for ix in idx]
    return dict(zip(edges, normalize_scores(s).tolist(), strict=True))


def pop_weight(edge_u: dict, alpha: float):
    """networkx の重みの関数: 長さ × (1 − α × u_e)。α は 0 以上 1 未満（コストを正に保つ）。"""
    if not 0.0 <= alpha < 1.0:
        raise ValueError(f"alpha は 0 以上 1 未満: {alpha}")
    return lambda a, b, d: d["length"] * (1.0 - alpha * edge_u.get((a, b), 0.0))


def weighted_round_trips(g: nx.Graph, origin, targets: list, edge_u: dict, alpha: float,
                         max_m: float = R.MAX_M, min_m: float = R.MIN_M) -> list[tuple[list, list]]:
    """未カバーの人を重みにした最短経路の往復の (行き, 帰り)。行き = 重みつきの最短経路で、本当の長さが
    min_m〜max_m のもの（長さだけの最短経路と同じものは除く）。帰り = t → 駅の最短経路（≤ max_m）。
    重みつきのコスト ≤ 長さ なので、cutoff = max_m で長さ ≤ max_m の行き先はすべて届く。"""
    wf = pop_weight(edge_u, alpha)
    _, pw = nx.single_source_dijkstra(g, origin, cutoff=max_m, weight=wf)
    d0, p0 = nx.single_source_dijkstra(g, origin, cutoff=max_m, weight="length")
    bd, bp = R.back_dist(g, origin, max_m)
    out = []
    for t in targets:
        if t not in pw or t not in bd or t not in d0 or pw[t] == p0[t]:
            continue
        if min_m <= R.path_length(g, pw[t]) <= max_m and simple_path(pw[t]):
            out.append((pw[t], bp[t]))
    return out


def dedupe(base: list, extra: list, key=lambda x: x) -> list:
    """extra のうち、base にも extra の前の方にも無いものだけ（base は変えない。並びは保つ）。"""
    seen = {key(x) for x in base}
    out = []
    for x in extra:
        k = key(x)
        if k not in seen:
            seen.add(k)
            out.append(x)
    return out


def trip_key(pair: tuple[list, list]) -> tuple:
    return tuple(pair[0]), tuple(pair[1])


# ---- 実験（データを使う。重い） ----

def variants() -> dict:
    """比べる方法。候補を増やす方法をすべてオフにした Strategy を基準に、方法ごとにオンにする。
    2026-12-06 からは本番の既定が abcd（a80 + b + c + d）。results/p4/candidates/ の表は、main fa1a34d の設定
    （所要時間は駅まわりの速さ、路線はカバーの最大だけ）で測った実験の記録。"""
    from . import p4_plan as P
    base = P.Strategy(**P.CANDIDATES_OFF)
    mk = lambda name, **kw: P.Strategy(**{**base.__dict__, "name": name, **kw})   # noqa: E731
    return {
        "baseline": mk("baseline"),
        "a_targets80": mk("a_targets80", n_targets=80, target_spacing_m=500.0),
        "a_targets120": mk("a_targets120", n_targets=120, target_spacing_m=400.0),
        "b_via": mk("b_via", via=True),
        "c_popweight": mk("c_popweight", pop_alphas=(0.5, 0.8)),
        "d_loops": mk("d_loops", loop_targets=24, loop_pairs=180),
        "abcd": mk("abcd", n_targets=80, target_spacing_m=500.0, via=True, pop_alphas=(0.5, 0.8),
                   loop_targets=24, loop_pairs=180),
        "b_via_wide": mk("b_via_wide", via=True, via_max_detour=2.0, via_max_pairs=200),
        "abd": mk("abd", n_targets=80, target_spacing_m=500.0, via=True, loop_targets=24, loop_pairs=180),
        "abcd_wide": mk("abcd_wide", n_targets=80, target_spacing_m=500.0, via=True, via_max_detour=2.0,
                        via_max_pairs=200, pop_alphas=(0.5, 0.8), loop_targets=24, loop_pairs=180),
    }


def evaluate(ctx, s) -> tuple[dict, dict]:
    """方法 s で計画を最後まで作り、指標・制約の確認・ILP の解き方を返す。返り値: (行, 計画)。"""
    from . import p4_plan as P
    from . import p4_report as REP
    t0 = time.perf_counter()
    net = P.build(ctx, s)
    t_build = time.perf_counter() - t0
    feats = REP._features(net)
    tt, deps, ch = REP._tables(net)
    checks = REP._checks(feats, tt, ch, net["stations"])
    m = P.metrics(ctx, net)
    sel = net["select_info"]
    row = {"variant": s.name, "candidates": int(net["n_candidates"]),
           "candidates_by_kind": net["n_candidates_by_kind"],
           "ilp_solve_s": sel.get("solve_s"), "ilp_build_s": sel.get("build_s"), "ilp_optimal": sel.get("optimal"),
           "ilp_mip_gap": sel.get("mip_gap"), "ilp_proven_1e-4": bool(sel.get("mip_gap", 1.0) <= 1e-4 + 1e-12),
           "ilp_time_limit_s": sel.get("time_limit_s"), "ilp_upper_bound": sel.get("upper_bound"),
           "build_total_s": round(t_build, 1),
           "people_newly_served": m["people_newly_served"],
           "diff_vs_production": m["people_newly_served"] - PRODUCTION["people_newly_served"],
           "routes": m["routes"], "loops": m["loops"], "stations_with_routes": m["stations_with_routes"],
           "routes_per_station": round(m["routes"] / max(m["stations_with_routes"], 1), 2),
           "mean_wait_min": m["mean_wait_min"], "mean_wait_riders_min": m.get("mean_wait_riders_min"),
           "mean_wait_newly_served_min": m.get("mean_wait_newly_served_min"),
           "departures_per_weekday": int(len(deps)), "buses_peak": m["buses_peak"],
           "chargers_total": m["chargers_total"], "chargers_max_per_station": m["chargers_max_per_station"],
           "min_km_left_incl_depot": m["min_km_left_incl_depot"],
           "riders_daily_total_mid": m.get("riders_daily_total_mid"),
           "riders_daily_existing": m.get("riders_daily_existing"),
           "riders_daily_induced_mid": m.get("riders_daily_induced_mid"),
           "all_constraints_met": bool(checks.drop(columns="route").all(axis=None)),
           "constraint_checks": {c: bool(checks[c].all()) for c in checks.columns if c != "route"},
           "new_route_kinds": pd.Series([r.get("origin", "base") for p in net["plans"] for r in p["routes"]])
           .value_counts().to_dict()}
    return row, net


def run(names: list[str]) -> None:
    from . import p4_plan as P
    vs = variants()
    OUT.mkdir(parents=True, exist_ok=True)
    ctx = P.load_context()
    for n in names:
        row, net = evaluate(ctx, vs[n])
        row["routes_detail"] = [{"route": r["name"], "origin": r.get("origin", "base"), "kind": r["kind"],
                                 "length_km": round(r["length_m"] / 1000, 2), "new_people": round(r["new_pop"])}
                                for p in net["plans"] for r in p["routes"]]
        (OUT / f"{n}.json").write_text(json.dumps(row, ensure_ascii=False, indent=1), encoding="utf-8")
        print(json.dumps({k: v for k, v in row.items() if k != "routes_detail"}, ensure_ascii=False), flush=True)


def summary() -> dict:
    rows = []
    for n in variants():
        f = OUT / f"{n}.json"
        if f.exists():
            rows.append({k: v for k, v in json.loads(f.read_text(encoding="utf-8")).items() if k != "routes_detail"})
    out = {"production_main_fa1a34d": PRODUCTION, "variants": rows,
           "notes": "ILP は HiGHS（scipy.optimize.milp）、mip_rel_gap 1e-4。Strategy の他の設定は本番と同じ既定。"}
    (OUT / "summary.json").write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    pd.DataFrame([{k: v for k, v in r.items() if not isinstance(v, dict)} for r in rows]).to_csv(
        OUT / "summary.csv", index=False)
    return out


def best(name: str) -> None:
    """方法 name の成果物を results/p4（feeder_*）と docs/p4/data.json に書き出す。"""
    from . import p4_demo as DEMO
    from . import p4_plan as P
    from . import p4_report as REP
    ctx = P.load_context()
    s = variants()[name]
    summ = REP.write(ctx, P.build(ctx, s))
    DEMO.OUT.write_text(json.dumps(DEMO.build(), ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(json.dumps({k: v for k, v in summ.items() if k not in ("stations_without", "assumptions")},
                     ensure_ascii=False, indent=1))


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    cmd, args = sys.argv[1], sys.argv[2:]
    if cmd == "run":
        run(args)
    elif cmd == "summary":
        print(json.dumps(summary(), ensure_ascii=False, indent=1))
    elif cmd == "best":
        best(args[0])
    else:
        raise SystemExit(f"不明なコマンド: {cmd}")


if __name__ == "__main__":
    main()
