"""問題4: 路線の選び方（貪欲法）が、本当の最適解（整数計画）にどれだけ近いかを測る。

■ 問題（予算つき最大被覆。tsh.p4_plan の選び方と同じ候補・重み・台数を使う）
  候補の路線 r ∈ R、人口のマス i（重み w_i = まだバス停から 400 m 以内にいない人。いる人は 0）、
  路線 r がカバーするマスの集合 S_r、路線 r を MAX_HEADWAY（この版は 30 分）間隔で走らせるのに要る台数 c_r = ⌈1 周の分（18 時）/ 30⌉、
  予算 B = 500 台 × 60% = 300 台、駅 s の候補の集合 R_s。
    最大化  Σ_i w_i y_i
    条件    y_i ≤ Σ_{r: i ∈ S_r} x_r      （マス i はどれかの選んだ路線が通るときだけカバー）
            Σ_r c_r x_r ≤ B                （最低限の運行が予算に収まる）
            Σ_{r ∈ R_s} x_r ≤ 3             （1 駅 3 本まで）
            x_r ∈ {0, 1},  0 ≤ y_i ≤ 1
  y は連続でよい（x が整数なら最適な y_i = min(1, Σ x_r) は自動的に 0 か 1）。
  同じ路線の組にカバーされるマスは 1 つにまとめる（重みを足す）。答えは変わらず、変数がずっと減る。

■ 比べるもの
  (a) 路線網の段: 駅ごとの貪欲法で残した候補（1 駅 3 本まで）の中で、比の貪欲法（本番）と整数計画の最適解
  (b) 2 段にする損: 駅ごとに絞る前の候補すべてで整数計画を解く（1 駅 3 本の条件つき）。本番（2 段の貪欲法）と比べる

使い方:
  python C:/Users/shoko/dev/tsh-wt/heavy.py <python> -m tsh.p4_optimality dump   # 候補を書き出す（重い。1 回だけ）
  python -m tsh.p4_optimality                                                    # 書き出した候補で解いて比べる
"""
from __future__ import annotations

import json
import pickle
import sys
import time
from dataclasses import dataclass

import numpy as np
import pandas as pd
from scipy.optimize import Bounds, LinearConstraint, milp
from scipy.sparse import csr_matrix, hstack

from . import common as C
from . import p4_fleet as F
from . import p4_routes as R

# 候補を増やした本番（a80 + b + c + d、路線ごとの所要時間）の候補。前の候補（p4/optimality/candidates.pkl）と、
# data を共有するほかのブランチの候補（p4_optimality_final/, p4_final_merge/）は上書きしない。
# カバー最大化の版は data/processed_v2/p4_maxcov_oneway にだけ書く
DUMP_DIR = C.PROCESSED / "p4_maxcov_oneway"
DUMP = DUMP_DIR / "optimality_candidates.pkl"
OUT = C.RESULTS / "p4" / "optimality"
TIME_LIMIT_S = 600.0
MIP_REL_GAP = 1e-6
BUDGET_SHARES = (0.2, 0.4, 0.6, 0.8, 1.0)   # 予算を変えても貪欲法が最適に近いかを見る（本番は 0.6）


@dataclass(frozen=True)
class Instance:
    """予算つき最大被覆の問題 1 つ。cov[r] は路線 r がカバーするマスの番号（weights の添字）。"""
    weights: np.ndarray
    cov: list
    cost: np.ndarray
    group: np.ndarray          # 路線ごとの駅の番号（1 駅あたりの本数の上限に使う）
    budget: int
    max_per_group: int | None = R.MAX_ROUTES

    def subset(self, keep: np.ndarray, budget: int | None = None) -> Instance:
        keep = np.asarray(keep)
        return Instance(self.weights, [self.cov[k] for k in keep], self.cost[keep], self.group[keep],
                        self.budget if budget is None else budget, self.max_per_group)


def objective(inst: Instance, chosen) -> float:
    """選んだ路線で新しくカバーする人（同じ人は 1 回だけ数える）。"""
    if len(chosen) == 0:
        return 0.0
    idx = np.unique(np.concatenate([inst.cov[r] for r in chosen]))
    return float(inst.weights[idx].sum())


def greedy_production(inst: Instance) -> list[int]:
    """本番と同じ比の貪欲法（tsh.p4_fleet.select_routes_cover をそのまま呼ぶ）。1 駅の上限は見ない
    （本番では駅ごとの段で 3 本以下に絞ってあるので、上限は自動的に守られる）。"""
    cands = [(r, int(inst.cost[r]), inst.cov[r]) for r in range(len(inst.cov))]
    keep, _ = F.select_routes_cover(cands, inst.weights, budget=inst.budget)
    return list(keep)


def greedy_grouped(inst: Instance) -> list[int]:
    """比の貪欲法に 1 駅あたりの本数の上限を足したもの（絞る前の候補すべてに 1 段で使う比較用）。"""
    covered = np.zeros(len(inst.weights), bool)
    per = np.zeros(int(inst.group.max()) + 1 if len(inst.group) else 1, int)
    used, chosen, left = 0, [], set(range(len(inst.cov)))
    while left:
        best, best_ratio = None, 0.0
        for r in left:
            if used + inst.cost[r] > inst.budget:
                continue
            if inst.max_per_group is not None and per[inst.group[r]] >= inst.max_per_group:
                continue
            idx = inst.cov[r]
            ratio = float(inst.weights[idx[~covered[idx]]].sum()) / max(int(inst.cost[r]), 1)
            if ratio > best_ratio:
                best, best_ratio = r, ratio
        if best is None:
            break
        chosen.append(best)
        used += int(inst.cost[best])
        per[inst.group[best]] += 1
        covered[inst.cov[best]] = True
        left.remove(best)
    return chosen


def aggregate_cells(inst: Instance) -> tuple[csr_matrix, np.ndarray, int]:
    """マス × 路線の行列を作り、重み 0 のマスを外し、同じ路線の組にカバーされるマスを 1 行にまとめる。
    返り値: (まとめた行列, まとめた重み, まとめる前のマスの数)。"""
    n_r = len(inst.cov)
    rows = np.concatenate(inst.cov) if n_r else np.zeros(0, int)
    cols = np.repeat(np.arange(n_r), [len(c) for c in inst.cov])
    used = np.unique(rows)
    used = used[inst.weights[used] > 0]
    pos = np.full(len(inst.weights), -1)
    pos[used] = np.arange(len(used))
    ok = pos[rows] >= 0
    a = csr_matrix((np.ones(ok.sum()), (pos[rows[ok]], cols[ok])), shape=(len(used), n_r))
    a.sum_duplicates()
    a.sort_indices()
    keys: dict[bytes, int] = {}
    rep, wsum = [], []
    for i in range(a.shape[0]):
        k = a.indices[a.indptr[i]:a.indptr[i + 1]].tobytes()
        j = keys.get(k)
        if j is None:
            keys[k] = len(rep)
            rep.append(i)
            wsum.append(float(inst.weights[used[i]]))
        else:
            wsum[j] += float(inst.weights[used[i]])
    return a[rep], np.array(wsum), len(used)


def solve_ilp(inst: Instance, time_limit: float = TIME_LIMIT_S, mip_rel_gap: float = MIP_REL_GAP) -> dict:
    """整数計画（HiGHS）。返り値: 選んだ路線、目的関数、上界（双対の限界）、ギャップ、時間、問題の大きさ。"""
    t0 = time.perf_counter()
    a, w, n_cells_raw = aggregate_cells(inst)
    n_r, n_k = a.shape[1], a.shape[0]
    c = np.r_[np.zeros(n_r), -w]
    cover = LinearConstraint(hstack([-a, _identity(n_k)], format="csr"), -np.inf, 0.0)
    cons = [cover, LinearConstraint(np.r_[inst.cost.astype(float), np.zeros(n_k)][None, :], -np.inf, inst.budget)]
    if inst.max_per_group is not None and n_r:
        groups = np.unique(inst.group)
        g = csr_matrix((np.ones(n_r), (np.searchsorted(groups, inst.group), np.arange(n_r))),
                       shape=(len(groups), n_r + n_k))
        cons.append(LinearConstraint(g, -np.inf, inst.max_per_group))
    integrality = np.r_[np.ones(n_r), np.zeros(n_k)]
    t1 = time.perf_counter()
    res = milp(c, constraints=cons, integrality=integrality, bounds=Bounds(0, 1),
               options={"time_limit": time_limit, "mip_rel_gap": mip_rel_gap, "disp": False})
    t2 = time.perf_counter()
    if res.x is None:
        raise RuntimeError(f"整数計画の解が得られない: {res.message}")
    chosen = [int(r) for r in np.flatnonzero(res.x[:n_r] > 0.5)]
    obj = objective(inst, chosen)          # y を使わず、選んだ路線から数え直す（数値の誤差を避ける）
    bound = -float(res.mip_dual_bound) if res.mip_dual_bound is not None else float("nan")
    return {"chosen": chosen, "objective": obj, "upper_bound": max(bound, obj), "status": int(res.status),
            "message": str(res.message), "optimal": res.status == 0,
            "mip_gap": (max(bound, obj) - obj) / max(obj, 1e-9), "build_s": round(t1 - t0, 2),
            "solve_s": round(t2 - t1, 2), "n_routes": n_r, "n_cells_raw": n_cells_raw,
            "n_cells_aggregated": n_k, "nonzeros": int(a.nnz) + n_k}


def _identity(n: int) -> csr_matrix:
    return csr_matrix((np.ones(n), (np.arange(n), np.arange(n))), shape=(n, n))



# ---- 候補の書き出し（重い。本番の計画の材料を読む） ----

def dump(path=DUMP) -> dict:
    """本番と同じ駅・候補・重み・台数を作り、最適化の実験に要るものだけを書き出す。"""
    from . import p4_plan as P
    from . import p4_speed as V
    ctx = P.load_context()
    # 候補は本番と同じ。select="greedy" にするのは、比べる相手の「駅ごとに 3 本へ絞る」前の方法の絞り込み
    # （shortlist_rank）を作るため（本番の select="ilp" では全候補が残り、(a) と (b) が同じになってしまう）
    s = P.Strategy(select="greedy")
    stations = list(P.candidate_stations(ctx, s).itertuples())
    w = ctx.pop["pop"].where(~ctx.pop.served, 0.0).to_numpy(float)
    cands = []
    for k, st in enumerate(stations):
        p = P.plan_station(ctx, st, s, keep_candidates=True)
        if not p.get("candidates"):
            continue
        speed = V.local_speed(ctx.links, st.stop_lat, st.stop_lon, fallback=ctx.city)
        rank = {c: j for j, c in enumerate(p["chosen_idx"])}
        for j, x in enumerate(p["candidates"]):
            # 1 周の時間は本番と同じ求め方（路線が通る道の GPS の速さ、遅い日の余裕つき。tsh.p4_route_speed）
            hrs = P.route_hours(ctx, x, speed, s, st)
            cyc = float(hrs.set_index("hour").cycle_min.loc[P.PEAK_HOUR])
            cands.append({"station": st.stop_name, "station_idx": k, "kind": x["kind"], "length_m": x["length_m"],
                          "cost": int(np.ceil(cyc / F.MAX_HEADWAY)), "cov": x["gcov"],
                          "shortlist_rank": rank.get(j, -1)})
        print(f"[dump] {k + 1}/{len(stations)} {st.stop_name}: {len(p['candidates'])} 候補", flush=True)
    used = np.unique(np.concatenate([c["cov"] for c in cands]))
    remap = np.full(len(w), -1, np.int64)
    remap[used] = np.arange(len(used))
    for c in cands:
        c["cov"] = remap[c["cov"]].astype(np.int32)
    out = {"weights": w[used], "cands": cands, "budget": int(P.FLEET * P.BASE_SHARE), "fleet": P.FLEET,
           "n_stations": len(stations), "n_cells_total": len(w)}
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "wb") as f:
        pickle.dump(out, f, protocol=pickle.HIGHEST_PROTOCOL)
    return out


def load_instance(path=DUMP) -> tuple[Instance, pd.DataFrame]:
    with open(path, "rb") as f:
        d = pickle.load(f)
    meta = pd.DataFrame([{k: v for k, v in c.items() if k != "cov"} for c in d["cands"]])
    meta["name"] = np.where(meta.shortlist_rank >= 0,
                            meta.station + " #" + (meta.shortlist_rank + 1).astype(str), "")
    inst = Instance(np.asarray(d["weights"], float), [c["cov"] for c in d["cands"]],
                    meta.cost.to_numpy(int), meta.station_idx.to_numpy(int), int(d["budget"]))
    return inst, meta


# ---- 比べる ----

def _row(label: str, inst: Instance, greedy: list[int], ilp: dict) -> dict:
    g = objective(inst, greedy)
    return {"case": label, "budget_buses": inst.budget, "candidates": len(inst.cov),
            "greedy_people": round(g), "greedy_routes": len(greedy),
            "greedy_buses": int(inst.cost[greedy].sum()) if greedy else 0,
            "ilp_people": round(ilp["objective"]), "ilp_routes": len(ilp["chosen"]),
            "ilp_buses": int(inst.cost[ilp["chosen"]].sum()) if ilp["chosen"] else 0,
            "ilp_upper_bound": round(ilp["upper_bound"]), "ilp_optimal": ilp["optimal"],
            "ilp_mip_gap_%": round(ilp["mip_gap"] * 100, 4),
            "greedy_vs_ilp_%": round(g / max(ilp["objective"], 1e-9) * 100, 2),
            "greedy_vs_bound_%": round(g / max(ilp["upper_bound"], 1e-9) * 100, 2),
            "solve_s": ilp["solve_s"], "build_s": ilp["build_s"], "n_cells_raw": ilp["n_cells_raw"],
            "n_cells_aggregated": ilp["n_cells_aggregated"], "nonzeros": ilp["nonzeros"]}


def _set_stats(inst: Instance, meta: pd.DataFrame, chosen) -> dict:
    """選んだ路線の組の特徴（なぜ差がつくかを見るため）。"""
    m = meta.iloc[list(chosen)]
    return {"routes": len(m), "stations": int(m.station.nunique()),
            "mean_buses_per_route": round(float(m.cost.mean()), 2),
            "mean_length_km": round(float(m.length_m.mean()) / 1000, 2), "loops": int((m.kind == "loop").sum()),
            "outside_shortlist": int((m.shortlist_rank < 0).sum()),
            "people_per_bus": round(objective(inst, list(chosen)) / max(int(m.cost.sum()), 1), 1)}


def compare(inst: Instance, meta: pd.DataFrame, time_limit: float = TIME_LIMIT_S, fleet: int = 500) -> dict:
    short = np.flatnonzero(meta.shortlist_rank.to_numpy() >= 0)
    rows, detail = [], {}
    for share in BUDGET_SHARES:
        budget = int(round(share * fleet))
        # (a) 路線網の段: 駅ごとに絞った候補の中で、本番の比の貪欲法 vs 最適解
        sub = inst.subset(short, budget=budget)
        g = greedy_production(sub)
        ilp = solve_ilp(sub, time_limit=time_limit)
        rows.append(_row(f"(a) network stage on shortlist: production greedy vs ILP, {share:.0%} of fleet",
                         sub, g, ilp))
        print(json.dumps(rows[-1], ensure_ascii=False), flush=True)
        # (b) 絞る前の候補すべて（1 駅 3 本まで）: 本番（2 段の貪欲法）と 1 段の貪欲法を、最適解と比べる
        full = inst.subset(np.arange(len(inst.cov)), budget=budget)
        full_ilp = solve_ilp(full, time_limit=time_limit)
        two_stage = [int(short[r]) for r in g]
        rows.append(_row(f"(b) all candidates: two-stage greedy (production) vs ILP, {share:.0%} of fleet",
                         full, two_stage, full_ilp))
        print(json.dumps(rows[-1], ensure_ascii=False), flush=True)
        t0 = time.perf_counter()
        one = greedy_grouped(full)
        t_one = time.perf_counter() - t0
        rows.append(_row(f"(b') all candidates: one-stage ratio-greedy (<=3/station) vs ILP, {share:.0%} of fleet",
                         full, one, full_ilp) | {"greedy_s": round(t_one, 2)})
        print(json.dumps(rows[-1], ensure_ascii=False), flush=True)
        if share == 0.6:
            detail = {
                "production_two_stage": _set_stats(full, meta, two_stage),
                "ilp_on_shortlist": _set_stats(full, meta, [int(short[r]) for r in ilp["chosen"]]),
                "one_stage_greedy_all": _set_stats(full, meta, one),
                "ilp_all": _set_stats(full, meta, full_ilp["chosen"]),
                "shortlist_candidates": _set_stats(full, meta, short),
                "all_candidates": _set_stats(full, meta, np.arange(len(meta))),
            }
    return {"rows": rows, "detail": detail}


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    if sys.argv[1:2] == ["dump"]:
        d = dump()
        print(f"[dump] {len(d['cands'])} 候補、{len(d['weights'])} マス → {DUMP}")
        return
    inst, meta = load_instance()
    res = compare(inst, meta)
    OUT.mkdir(parents=True, exist_ok=True)
    summary = {
        "problem": "budgeted maximum coverage (Problem 4 feeder route selection)",
        "weights": "people per 100 m WorldPop cell not yet within 400 m of a bus stop (served cells weigh 0)",
        "cost": "buses for a 20-minute service at 18:00 = ceil(cycle_min / 20)",
        "budget_production_buses": int(inst.budget),
        "stations_with_candidates": int(meta.station.nunique()),
        "candidates_all": len(meta), "candidates_shortlist": int((meta.shortlist_rank >= 0).sum()),
        "solver": "scipy.optimize.milp (HiGHS)", "time_limit_s": TIME_LIMIT_S, "mip_rel_gap": MIP_REL_GAP,
        "results": res["rows"], "detail": res["detail"],
    }
    (OUT / "optimality.json").write_text(json.dumps(summary, ensure_ascii=False, indent=1), encoding="utf-8")
    pd.DataFrame(res["rows"]).to_csv(OUT / "optimality.csv", index=False)


if __name__ == "__main__":
    main()
