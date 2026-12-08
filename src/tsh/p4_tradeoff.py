"""問題4: カバーと利用者の兼ね合いの曲線（Jarrett Walker の ridership vs coverage）。

本番の路線の選び方（tsh.p4_plan._select_ilp = 予算つき最大被覆の整数計画）に「選んだ路線の推定利用者の合計 ≥ ε」
の制約を足し、ε を変えて解く（ε 制約法）。候補・台数（コスト）・予算・1 駅 3 本までは本番と同じ。

■ 候補ごとの利用者（選ぶ前に決まる量）
  最低限の運行（ピークの 1 周 / 30 分（この版。main は 20 分） の切り上げの台数を終日走らせる）での、マスごとの 1 日の利用者
  ρ_rc = 既存の乗りかえ + 増える分（中央）。式は tsh.p4_riders.daily_riders と同じで、マスの重み w_rc = 1
  （その路線だけがマスをカバーするとき）。本番の数え方では、同じマスを n 本でカバーすると 1/n ずつに分ける
  （cover_weights）ので、路線の組 X の利用者は Σ_c Σ_{r∈X} ρ_rc / n_c(X)（「分ける」数え方）。

■ 整数計画（マスの扱いを本番と整合させる）
  本番と同じく、同じ路線の組にカバーされるマスを 1 つのまとまり K にする。z_rK = まとまり K の人を路線 r に
  割り当てる割合（0〜1）として
    最大化  Σ_K w_K Σ_r z_rK                    （新しくカバーする人。本番の目的関数と同じ）
    条件    z_rK ≤ x_r,  Σ_r z_rK ≤ 1,  Σ_r c_r x_r ≤ B,  1 駅 3 本まで
            Σ_rK ρ_rK z_rK + Σ_r ρ0_r x_r ≥ ε    （利用者の制約）
  ρ0_r は、ILP の重みが 0 のマス（デリーの外）から来る利用者（本番の利用者の数え方には入るので足しておく）。
  x が整数なら、カバーの項は本番の整数計画と同じ値になる。利用者の項は、重なるマスを「いちばん利用者の多い路線に
  まとめて割り当てる」数え方で、本番の「等分する」数え方以上になる（近似。重なりが無ければ一致）。
  曲線の縦軸には、選んだ組を本番の「分ける」数え方で数え直した値を使い、ILP の値も並べて書く。

使い方:
  python C:/Users/shoko/dev/tsh-wt/heavy.py <python> -m tsh.p4_tradeoff dump    # 候補とマスごとの利用者（重い）
  python C:/Users/shoko/dev/tsh-wt/heavy.py <python> -m tsh.p4_tradeoff curve   # ε を変えて解く → 曲線
  python C:/Users/shoko/dev/tsh-wt/heavy.py <python> -m tsh.p4_tradeoff plans   # 3 点の計画を最後まで作る（重い）
  python -m tsh.p4_tradeoff figure                                             # 図と summary.json を作り直す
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
from scipy.sparse import csr_matrix

from . import common as C
from . import p4_routes as R

# 候補を増やした本番（a80 + b + c + d）・路線ごとの所要時間での候補。前の版の候補（p4_tradeoff/candidates.pkl）と、
# data を共有するほかのブランチの候補（p4_tradeoff_final/, p4_final_merge/）は上書きしない。
# カバー最大化の版（exp/p4-max-coverage）は data/processed_v2/p4_maxcov_oneway にだけ書く
DUMP = C.PROCESSED / "p4_maxcov_oneway" / "tradeoff_candidates.pkl"
OUT = C.RESULTS / "p4" / "tradeoff"
IMG = C.ROOT / "docs" / "img" / "p4_tradeoff.png"
N_POINTS = 10              # 曲線の点（両端を含む）
TIME_LIMIT_S = 300.0
# 本番の 2 段の整数計画の各段の時間の上限（候補 4,857 本で 2 段目は約 380 秒かかった）
TWO_STAGE_TIME_LIMIT_S = 900.0
# 2 段の整数計画の答えの置き場（同じ候補・重み・利用者・予算なら同じ答えなので、感度分析・比較で使い回す）
# （カバー最大化の版はほかの版の置き場 p4_final_select_cache に書かない）
SELECT_CACHE = C.PROCESSED / "p4_maxcov_oneway" / "select_cache"
MIP_REL_GAP = 1e-3
COVER_TIE = 1e-6           # 両端の 2 段目: 1 段目の最適値の (1 − COVER_TIE) 以上を保つ
PLAN_POINTS = ("cover_max", "middle", "knee", "riders_max")


@dataclass(frozen=True)
class TradeoffInstance:
    """weights[i] = マス i の新しくカバーしうる人（本番の ILP の重み）。cov[r] = 路線 r がカバーするマス、
    rho[r] = cov[r] と同じ並びのマスごとの利用者（その路線だけがカバーするとき）、
    rho0[r] = 重み 0 のマスからの利用者。"""
    weights: np.ndarray
    cov: list
    rho: list
    rho0: np.ndarray
    cost: np.ndarray
    group: np.ndarray
    budget: int
    max_per_group: int | None = R.MAX_ROUTES


# ---------- 計算（データを読まない部分。テストする）----------

def cover_of(inst: TradeoffInstance, chosen) -> float:
    """選んだ路線で新しくカバーする人（同じ人は 1 回）。"""
    chosen = list(chosen)
    if not chosen:
        return 0.0
    idx = np.unique(np.concatenate([inst.cov[r] for r in chosen]))
    return float(inst.weights[idx].sum())


def riders_split(inst: TradeoffInstance, chosen) -> float:
    """本番の数え方: 同じマスを n 本でカバーすると 1/n ずつ（tsh.p4_ridership.cover_weights）。"""
    chosen = list(chosen)
    if not chosen:
        return 0.0
    cnt = np.bincount(np.concatenate([inst.cov[r] for r in chosen]), minlength=len(inst.weights))
    return float(sum((inst.rho[r] / cnt[inst.cov[r]]).sum() + inst.rho0[r] for r in chosen))


def riders_assign(inst: TradeoffInstance, chosen) -> float:
    """整数計画の数え方: 重なるマスは、カバーする路線のうち利用者のいちばん多い路線に数える。"""
    chosen = list(chosen)
    if not chosen:
        return 0.0
    best = np.zeros(len(inst.weights))
    for r in chosen:
        np.maximum.at(best, inst.cov[r], inst.rho[r])
    return float(best.sum() + inst.rho0[chosen].sum())


def riders_ilp(inst: TradeoffInstance, chosen, agg: tuple | None = None) -> float:
    """整数計画の利用者の項の値: まとまり K ごとに、選んだ路線のうち ρ_rK のいちばん大きい路線に割り当てる
    （まとまりの中のマスは同じ路線に割り当てるので、riders_assign 以下・riders_split 以上）。"""
    chosen = list(chosen)
    if not chosen:
        return 0.0
    _, rho, _ = aggregate(inst) if agg is None else agg
    return float(rho[:, chosen].max(axis=1).toarray().sum() + inst.rho0[chosen].sum())


def aggregate(inst: TradeoffInstance) -> tuple[csr_matrix, csr_matrix, np.ndarray]:
    """重み > 0 のマスを、カバーする路線の組が同じものどうしでまとめる。
    返り値: (まとまり × 路線 の 0/1 行列, まとまり × 路線 の利用者の和, まとまりの重み)。"""
    n_r = len(inst.cov)
    rows = np.concatenate(inst.cov) if n_r else np.zeros(0, int)
    vals = np.concatenate(inst.rho) if n_r else np.zeros(0)
    cols = np.repeat(np.arange(n_r), [len(c) for c in inst.cov])
    ok = inst.weights[rows] > 0
    rows, vals, cols = rows[ok], vals[ok], cols[ok]
    used = np.unique(rows)
    pos = np.full(len(inst.weights), -1)
    pos[used] = np.arange(len(used))
    a = csr_matrix((np.ones(len(rows)), (pos[rows], cols)), shape=(len(used), n_r))
    a.sum_duplicates()
    a.sort_indices()
    rho = csr_matrix((vals, (pos[rows], cols)), shape=(len(used), n_r))
    keys: dict[bytes, int] = {}
    grp = np.empty(len(used), int)
    for i in range(len(used)):
        k = a.indices[a.indptr[i]:a.indptr[i + 1]].tobytes()
        grp[i] = keys.setdefault(k, len(keys))
    m = csr_matrix((np.ones(len(used)), (grp, np.arange(len(used)))), shape=(len(keys), len(used)))
    a_k = (m @ a)
    a_k.data[:] = 1.0
    return a_k.tocsr(), (m @ rho).tocsr(), np.asarray(m @ inst.weights[used]).ravel()


def solve(inst: TradeoffInstance, objective: str = "cover", min_riders: float | None = None,
          min_cover: float | None = None, time_limit: float = TIME_LIMIT_S, mip_rel_gap: float = MIP_REL_GAP,
          soft_cover: bool = False, presolve: bool = True) -> dict:
    """objective: cover（新しくカバーする人を最大）か riders（利用者・割り当ての数え方を最大）。
    min_riders: 利用者（整数計画の数え方 = riders_ilp）≥ ε。min_cover: カバー ≥ この値（両端の 2 段目に使う）。
    soft_cover=True: min_cover を「足りない分 v ≥ 0 に罰 M = 候補の利用者の合計」にする（カバー + v ≥ min_cover、
    目的から M v を引く）。どの組も実行可能になるので HiGHS が解を見つけやすい。v > 0 の解は、利用者の増分 < M v
    ≤ 利用者の合計 なので v < 1 人分にとどまる（cover_shortfall で報告する）。厳しい制約で解が見つからないときに使う。
    presolve: HiGHS の前処理。目的の係数のうち 1e-9 未満（利用者の丸めの誤差。7e-15 など）は 0 にする
    （HiGHS が「小さすぎる係数」と警告し、前処理が数百秒止まることがあった）。"""
    t0 = time.perf_counter()
    agg = aggregate(inst)
    a, rho, w = agg
    a = a.tocoo()
    rho_nz = np.asarray(rho[a.row, a.col]).ravel()
    n_r, n_z = len(inst.cov), a.nnz
    soft = bool(soft_cover and min_cover is not None)
    n_x = n_r + n_z + int(soft)            # soft なら最後の列がカバーの足りない分 v
    xz = np.arange(n_z)
    # z_j − x_r(j) ≤ 0
    link = csr_matrix((np.r_[np.ones(n_z), -np.ones(n_z)], (np.r_[xz, xz], np.r_[n_r + xz, a.col])),
                      shape=(n_z, n_x))
    one = csr_matrix((np.ones(n_z), (a.row, n_r + xz)), shape=(a.shape[0], n_x))
    pad = np.zeros(int(soft))
    cover_row = np.r_[np.zeros(n_r), w[a.row], pad]
    rider_row = np.r_[inst.rho0, rho_nz, pad]
    cons = [LinearConstraint(link, -np.inf, 0.0), LinearConstraint(one, -np.inf, 1.0),
            LinearConstraint(np.r_[inst.cost.astype(float), np.zeros(n_z), pad][None, :], -np.inf, inst.budget)]
    if inst.max_per_group is not None and n_r:
        groups = np.unique(inst.group)
        g = csr_matrix((np.ones(n_r), (np.searchsorted(groups, inst.group), np.arange(n_r))),
                       shape=(len(groups), n_x))
        cons.append(LinearConstraint(g, -np.inf, inst.max_per_group))
    if min_riders is not None:
        cons.append(LinearConstraint(rider_row[None, :], min_riders, np.inf))
    if min_cover is not None:
        row = cover_row.copy()
        if soft:
            row[-1] = 1.0                  # カバー + v ≥ min_cover
        cons.append(LinearConstraint(row[None, :], min_cover, np.inf))
    c = -(cover_row if objective == "cover" else rider_row)
    c[np.abs(c) < 1e-9] = 0.0
    lb, ub = np.zeros(n_x), np.ones(n_x)
    if soft:
        c[-1] = float(rider_row.sum() if objective == "riders" else cover_row.sum()) + 1.0
        ub[-1] = float(min_cover)
    integrality = np.r_[np.ones(n_r), np.zeros(n_z), pad]
    res = milp(c, constraints=cons, integrality=integrality, bounds=Bounds(lb, ub),
               options={"time_limit": time_limit, "mip_rel_gap": mip_rel_gap, "disp": False, "presolve": presolve})
    if res.x is None:
        raise RuntimeError(f"整数計画の解が得られない: {res.message}")
    chosen = [int(r) for r in np.flatnonzero(res.x[:n_r] > 0.5)]
    bound = -float(res.mip_dual_bound) if res.mip_dual_bound is not None else float("nan")
    shortfall = float(res.x[-1]) if soft else 0.0
    return {"chosen": chosen, "cover": cover_of(inst, chosen), "riders_assign": riders_assign(inst, chosen),
            "riders_ilp": riders_ilp(inst, chosen, agg), "riders_split": riders_split(inst, chosen),
            "buses": int(inst.cost[chosen].sum()) if chosen else 0,
            "optimal": res.status == 0, "status": int(res.status), "objective_bound": bound,
            "mip_gap": float(getattr(res, "mip_gap", np.nan) or 0.0), "solve_s": round(time.perf_counter() - t0, 2),
            "n_groups": int(a.shape[0]), "n_assign_vars": int(n_z), "soft_cover": soft,
            "cover_shortfall": round(shortfall, 3), "presolve": bool(presolve)}


def eps_grid(lo: float, hi: float, n: int = N_POINTS) -> list[float]:
    """両端の間の ε（両端を除く n − 2 点、等間隔）。"""
    if n < 3 or hi <= lo:
        return []
    return [lo + (hi - lo) * k / (n - 1) for k in range(1, n - 1)]


def ridership_share(r: float, r_lo: float, r_hi: float) -> float:
    """曲線上の位置: カバー最大の端 = 0、利用者最大の端 = 1（利用者で測る）。"""
    return float(np.clip((r - r_lo) / (r_hi - r_lo), 0.0, 1.0)) if r_hi > r_lo else 0.0


def walker_split(floor_buses: int, demand_buses: int) -> dict:
    """Walker の比率の見せ方: 台数のうち、カバーのための最低限の運行（30 分間隔）と、利用者で配った増便の割合。"""
    tot = max(floor_buses + demand_buses, 1)
    return {"coverage_buses": int(floor_buses), "ridership_buses": int(demand_buses),
            "coverage_%": round(100 * floor_buses / tot, 1), "ridership_%": round(100 * demand_buses / tot, 1)}


# ---------- 候補の書き出し（重い）----------

def cell_riders(b: dict, station: str, stops: np.ndarray, kind: str, length_km: float, headway: float,
                speed: float, walk_m: float) -> tuple[np.ndarray, np.ndarray]:
    """1 本の路線だけがあるときの、マスごとの 1 日の利用者（既存 + 増える分の中央）。式は tsh.p4_riders と同じ。"""
    from . import p4_induced as IN
    from . import p4_ridership as RD
    from . import p4_riders as RID
    cells = RD.cells_of_stops(b, {0: stops}, walk_m)[0]
    c = cells[b["unserved"][cells]]
    s = b["sid"][station]
    sx = IN.station_xy(b, s)
    u = float(b["u"][s])
    ones = np.ones(len(c))
    _, rw = RD._potential(b, c, ones, sx, u, RD.FEEDER_CAPTURE)
    exist = b["w"][c] * rw * u * RD.FEEDER_CAPTURE
    geo = IN.route_cells(b, stops, kind, length_km, sx, c)
    ind, _ = IN.induced_cells(b, s, c, ones, geo, headway, speed, RID.SCENARIO, b["lam"],
                              float(b["gbar"].get(s, 0.0)))
    return c, (exist + ind) * b["svc_share"][s]


def candidate_riders(plans: list[dict], rows: pd.DataFrame, cands: list) -> list[dict]:
    """候補ごとの、最低限の運行（ピークの台数 c_r を終日）でのマスごとの 1 日の利用者（tsh.p4_plan の路線網の段から
    呼ぶ）。cands は p4_plan._select_network と同じ (名前, c_r, gcov, 駅の番号)。返り値は cands と同じ並び。"""
    from . import p4_plan as P
    from . import p4_riders as RID
    from . import p4_schedule as S
    bands = {}
    for name, cost, _, _ in cands:
        x = rows[rows.route == name]
        bands[name] = [S.Band(b, h0 * 60, h1 * 60, cost, float(x[(x.hour >= h0) & (x.hour < h1)].cycle_min.max()))
                       for b, (h0, h1) in P.BANDS.items()]
    hw, sp = P._service(rows, bands)
    b = RID.plan_base()
    info = {r["name"]: (p["station"], r) for p in plans for r in p["routes"]}
    out = []
    for name, _, _, _ in cands:
        station, r = info[name]
        c, rho = cell_riders(b, station, np.asarray(r["stops"], float), r["kind"], r["length_m"] / 1000,
                             float(hw[name]), float(sp[name]), R.WALK_M)
        out.append({"rcells": c.astype(np.int64), "rho": rho, "headway_min": float(hw[name]),
                    "speed_km_min": float(sp[name])})
    return out


def instance_from(w: np.ndarray, cands: list, riders: list[dict], budget: int) -> TradeoffInstance:
    """ILP のマスは本番と同じ gcov（重み > 0）。利用者は gcov のマスに載せ、gcov に無いマスの分は rho0 に入れる。"""
    w = np.asarray(w, float)
    cov, rho, rho0 = [], [], []
    for (_, _, gcov, _), rd in zip(cands, riders, strict=True):
        g = np.asarray(gcov)
        g = g[w[g] > 0]
        val = pd.Series(np.asarray(rd["rho"], float), index=np.asarray(rd["rcells"]))
        on = val.reindex(g).fillna(0.0).to_numpy()
        cov.append(g)
        rho.append(on)
        rho0.append(float(val.sum() - on.sum()))
    return TradeoffInstance(w, cov, rho, np.array(rho0), np.array([c[1] for c in cands], int),
                            np.array([c[3] for c in cands], int), int(budget))


def solve_robust(inst: TradeoffInstance, objective: str = "cover", **kw) -> dict:
    """solve を、解が見つからない（時間切れ）ときに解き方を変えてやり直す。下限（min_cover / min_riders）のある問題は
    HiGHS の前処理が数百秒止まって解が無いまま時間切れになることがあった（一方通行 6 m の道の網、候補 5,109 本、
    利用者を最大にする 2 段目）ので、前処理なしを先に試す。それでもだめで min_cover があれば、下限を罰つき
    （soft_cover）にする。"""
    bounded = kw.get("min_cover") is not None or kw.get("min_riders") is not None
    tries = [{"presolve": False}, {"presolve": True}] if bounded else [{"presolve": True}, {"presolve": False}]
    if kw.get("min_cover") is not None:
        tries.append({"presolve": False, "soft_cover": True})
    err = None
    for t in tries:
        try:
            return solve(inst, objective, **kw, **t)
        except RuntimeError as e:
            err = e
            print(f"[solve] 解が見つからない（{objective}, {t}）: {e}", flush=True)
    raise RuntimeError(f"整数計画の解が得られない（{len(tries)} 通り試した）: {err}")


def cover_lp_reduced_costs(inst: TradeoffInstance) -> tuple[float, np.ndarray]:
    """カバーを最大にする整数計画の LP 緩和（x を 0〜1 に）を解き、(LP の最適値, 路線ごとの被約費用) を返す。
    被約費用 d_r ≥ 0 は「x_r を 1 にすると LP の値が少なくとも d_r 下がる」量（x_r が下限 0 にあるとき）。"""
    from scipy.optimize import linprog
    from scipy.sparse import hstack, identity, vstack
    a, _, w = aggregate(inst)
    n_k, n_r = a.shape
    rows = [hstack([-a, identity(n_k)]), csr_matrix(np.r_[inst.cost.astype(float), np.zeros(n_k)][None, :])]
    rhs = [np.zeros(n_k), [inst.budget]]
    if inst.max_per_group is not None and n_r:
        groups = np.unique(inst.group)
        g = csr_matrix((np.ones(n_r), (np.searchsorted(groups, inst.group), np.arange(n_r))), shape=(len(groups), n_r))
        rows.append(hstack([g, csr_matrix((len(groups), n_k))]))
        rhs.append(np.full(len(groups), float(inst.max_per_group)))
    res = linprog(np.r_[np.zeros(n_r), -w], A_ub=vstack(rows).tocsr(), b_ub=np.concatenate(rhs), bounds=(0, 1),
                  method="highs")
    if res.status != 0:
        raise RuntimeError(f"LP 緩和が解けない: {res.message}")
    return -float(res.fun), np.maximum(np.asarray(res.lower.marginals[:n_r], float), 0.0)


def subset(inst: TradeoffInstance, keep: np.ndarray) -> TradeoffInstance:
    keep = np.asarray(keep, int)
    return TradeoffInstance(inst.weights, [inst.cov[k] for k in keep], [inst.rho[k] for k in keep], inst.rho0[keep],
                            inst.cost[keep], inst.group[keep], inst.budget, inst.max_per_group)


def prune_for_cover(inst: TradeoffInstance, min_cover: float) -> np.ndarray:
    """カバー ≥ min_cover を満たす解に入りえない路線を外す（被約費用による固定。厳密）: LP の最適値 − d_r < min_cover
    なら、x_r = 1 の解はどれもカバーが min_cover に届かない。返り値は残す路線の番号。"""
    z_lp, d = cover_lp_reduced_costs(inst)
    return np.flatnonzero(z_lp - d >= min_cover - 1e-6 * max(abs(min_cover), 1.0))


def instance_key(inst: TradeoffInstance, *extra) -> str:
    """問題の中身（重み・カバー・利用者・台数・駅・予算）と extra から作るハッシュ。"""
    import hashlib
    h = hashlib.sha256()
    for arr in (inst.weights, inst.rho0, inst.cost, inst.group):
        h.update(np.ascontiguousarray(arr, float).tobytes())
    for c, r in zip(inst.cov, inst.rho, strict=True):
        h.update(np.ascontiguousarray(c, np.int64).tobytes())
        h.update(np.ascontiguousarray(np.round(r, 9), float).tobytes())
        h.update(b"|")
    h.update(repr((inst.budget, inst.max_per_group) + extra).encode())
    return h.hexdigest()


def two_stage_cached(inst: TradeoffInstance, slack: float, time_limit: float = TWO_STAGE_TIME_LIMIT_S,
                     mip_rel_gap: float = 1e-4, cache_dir=SELECT_CACHE) -> dict:
    """two_stage と同じ。同じ問題を前に解いていれば、その答え（cache_dir の JSON）を使う。"""
    key = instance_key(inst, round(slack, 9), mip_rel_gap)
    f = cache_dir / f"{key}.json"
    if f.exists():
        return json.loads(f.read_text(encoding="utf-8")) | {"cached": True}
    res = two_stage(inst, slack, time_limit=time_limit, mip_rel_gap=mip_rel_gap)
    cache_dir.mkdir(parents=True, exist_ok=True)
    keep = {k: v for k, v in res.items() if isinstance(v, (int, float, bool, str, list)) or v is None}
    f.write_text(json.dumps(keep, default=float), encoding="utf-8")
    return res | {"cached": False}


def two_stage(inst: TradeoffInstance, slack: float, time_limit: float = TIME_LIMIT_S,
              mip_rel_gap: float = 1e-4) -> dict:
    """本番の選び方（Strategy.coverage_slack > 0）: (1) 新しくカバーする人の最大 C* を求め、(2) カバー ≥ (1 − slack) C*
    を保ったまま推定利用者（整数計画の数え方）を最大にする。返り値は (2) の解に C* を足したもの。
    (2) の前に、カバー ≥ (1 − slack) C* の解に入りえない路線を被約費用で外す（prune_for_cover。答えは変わらない）。
    候補が増えると (2) は時間の上限までに解が見つからないことがあったため（候補 4,857 本で 300 秒）。
    各段は solve_robust（解が無いまま時間切れなら、前処理なし・あり、罰つきの下限でやり直す）。
    それでも (2) の解が得られなければ (1) の解を返す（second_stage_fallback = True）。"""
    first = solve_robust(inst, "cover", time_limit=time_limit, mip_rel_gap=mip_rel_gap)
    c_star = first["cover"]
    min_cover = (1.0 - slack) * c_star
    keep = prune_for_cover(inst, min_cover)
    meta = {"cover_max": c_star, "slack": slack, "first_optimal": first["optimal"], "first_mip_gap": first["mip_gap"],
            "first_solve_s": first["solve_s"], "candidates_second_stage": int(len(keep)),
            "candidates_total": int(len(inst.cov))}
    try:
        second = solve_robust(subset(inst, keep), "riders", min_cover=min_cover, time_limit=time_limit,
                       mip_rel_gap=mip_rel_gap)
    except RuntimeError as e:
        print(f"[two_stage] 2 段目の解が得られないので 1 段目の解を使う: {e}", flush=True)
        return first | meta | {"second_stage_fallback": True}
    chosen = [int(keep[r]) for r in second["chosen"]]
    return second | {"chosen": chosen} | meta | {"second_stage_fallback": False}


def dump(path=DUMP) -> dict:
    """本番と同じ候補・重み・台数と、候補ごとのマスの利用者を書き出す（曲線を何度も解くため）。
    先に候補だけを書き、そのあと本番の選び方（2 段の整数計画）で選んだ路線の印をつけて書き直す。"""
    from . import p4_plan as P
    ctx = P.load_context()
    s = P.Strategy()
    t0 = time.perf_counter()
    _, plans, rows = P.candidate_pool(ctx, s)           # 本番の build と同じ候補（候補を増やす方法・所要時間も同じ）
    cands, w, budget = P.network_candidates(ctx, plans, rows)
    print(f"[dump] 候補 {len(cands)} 本（{time.perf_counter() - t0:.0f} 秒）", flush=True)
    riders = candidate_riders(plans, rows, cands)
    print(f"[dump] 候補ごとの利用者（{time.perf_counter() - t0:.0f} 秒）", flush=True)
    info = {r["name"]: (p["station"], r) for p in plans for r in p["routes"]}
    out = []
    mismatch = 0
    for (name, cost, gcov, i), rd in zip(cands, riders, strict=True):
        station, r = info[name]
        g, c = np.asarray(gcov), rd["rcells"]
        mismatch += len(set(g[w[g] > 0].tolist()) ^ set(c[w[c] > 0].tolist()))
        out.append({"name": name, "station": station, "station_idx": i, "kind": r["kind"],
                    "length_km": r["length_m"] / 1000, "cost": cost, "gcov": g.astype(np.int64)} | rd
                   | {"production": False})
    d = {"weights": w, "cands": out, "budget": budget, "fleet": P.FLEET, "cell_set_mismatch": int(mismatch),
         "production_routes": [], "coverage_slack": s.coverage_slack}
    _save(d, path)
    inst = instance_from(w, cands, riders, budget)
    if s.coverage_slack > 0:
        prod = {cands[k][0] for k in two_stage_cached(inst, s.coverage_slack)["chosen"]}
    else:
        prod = set(P._select_ilp(cands, w, budget))
    for c in out:
        c["production"] = c["name"] in prod
    d["production_routes"] = sorted(prod)
    _save(d, path)
    print(f"[dump] {len(out)} 候補、本番 {len(prod)} 路線、マスの組の食い違い {mismatch}"
          f"（{time.perf_counter() - t0:.0f} 秒）", flush=True)
    return d


def _save(d: dict, path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "wb") as f:
        pickle.dump(d, f, protocol=pickle.HIGHEST_PROTOCOL)


def load_instance(path=DUMP) -> tuple[TradeoffInstance, pd.DataFrame, dict]:
    with open(path, "rb") as f:
        d = pickle.load(f)
    cands = [(c["name"], c["cost"], c["gcov"], c["station_idx"]) for c in d["cands"]]
    inst = instance_from(d["weights"], cands, d["cands"], int(d["budget"]))
    meta = pd.DataFrame([{k: v for k, v in c.items() if k not in ("gcov", "rcells", "rho")} for c in d["cands"]])
    return inst, meta, d


# ---------- 曲線 ----------

def _point(label: str, eps: float | None, res: dict, meta: pd.DataFrame) -> dict:
    m = meta.iloc[res["chosen"]]
    return {"point": label, "eps_riders_ilp": None if eps is None else round(eps, 1),
            "newly_served": round(res["cover"]), "riders_min_service_split": round(res["riders_split"], 1),
            "riders_min_service_ilp": round(res["riders_ilp"], 1),
            "riders_min_service_assign_cells": round(res["riders_assign"], 1), "routes": len(m),
            "stations": int(m.station.nunique()), "floor_buses": res["buses"],
            "loops": int((m.kind == "loop").sum()), "mean_length_km": round(float(m.length_km.mean()), 2),
            "routes_shared_with_current_plan": int(m.production.sum()),
            "optimal": res.get("optimal"), "mip_gap": res.get("mip_gap"), "solve_s": res.get("solve_s"),
            "routes_list": list(m.name)}


def curve(inst: TradeoffInstance, meta: pd.DataFrame, n: int = N_POINTS) -> list[dict]:
    pts = []
    c1 = solve_robust(inst, "cover")
    cmax = solve_robust(inst, "riders", min_cover=c1["cover"] * (1 - COVER_TIE))
    pts.append(_point("cover_max", None, cmax, meta))
    print(json.dumps({k: v for k, v in pts[-1].items() if k != "routes_list"}), flush=True)
    r1 = solve_robust(inst, "riders")
    rmax = solve_robust(inst, "cover", min_riders=r1["riders_ilp"] * (1 - COVER_TIE))
    lo, hi = cmax["riders_ilp"], rmax["riders_ilp"]
    for k, eps in enumerate(eps_grid(lo, hi, n), 1):
        res = solve_robust(inst, "cover", min_riders=eps)
        pts.append(_point(f"eps_{k}", eps, res, meta))
        print(json.dumps({k2: v for k2, v in pts[-1].items() if k2 != "routes_list"}), flush=True)
    pts.append(_point("riders_max", None, rmax, meta))
    prod = [int(i) for i in np.flatnonzero(meta.production.to_numpy())]
    pr = {"chosen": prod, "cover": cover_of(inst, prod), "riders_split": riders_split(inst, prod),
          "riders_assign": riders_assign(inst, prod), "riders_ilp": riders_ilp(inst, prod),
          "buses": int(inst.cost[prod].sum())}
    pts.append(_point("current_plan", None, pr, meta))
    for p in pts:
        p["ridership_position"] = round(ridership_share(p["riders_min_service_ilp"], lo, hi), 3)
    return pts


def middle_point(pts: list[dict]) -> str:
    """3 点の計画の「中間」: 曲線の内側の点のうち、位置が 0.5 にいちばん近い点。"""
    inner = [p for p in pts if p["point"].startswith("eps_")]
    return min(inner, key=lambda p: abs(p["ridership_position"] - 0.5))["point"]


def knee_point(pts: list[dict]) -> str:
    """曲線の「ひざ」: 両端を (1, 0) と (0, 1) に正規化したとき、両端を結ぶ直線からいちばん遠い内側の点
    （カバーをほとんど減らさずに利用者を増やせる限界の目安）。"""
    by = {p["point"]: p for p in pts}
    c0, c1 = by["riders_max"]["newly_served"], by["cover_max"]["newly_served"]
    inner = [p for p in pts if p["point"].startswith("eps_")]
    return max(inner, key=lambda p: (p["newly_served"] - c0) / max(c1 - c0, 1) + p["ridership_position"])["point"]


# ---------- 3 点の計画（重い）----------

PLAN_KEYS = ("stations_with_routes", "routes", "buses_peak", "people_newly_served", "riders_daily_existing",
             "riders_daily_induced_mid", "riders_daily_total_mid", "riders_per_bus_mid", "mean_wait_min",
             "mean_wait_riders_min", "mean_wait_newly_served_min", "floor_buses", "demand_buses",
             "min_km_left_incl_depot", "chargers_total", "all_range_ok", "routes_under_50_riders")


def run_plans(pts: list[dict]) -> list[dict]:
    from . import p4_plan as P
    by = {p["point"]: p for p in pts}
    pick = {"cover_max": "cover_max", "middle": middle_point(pts), "knee": knee_point(pts),
            "riders_max": "riders_max"}
    ctx = P.load_context()
    out = []
    for label, key in pick.items():
        names = tuple(by[key]["routes_list"])
        t0 = time.perf_counter()
        net = P.build(ctx, P.Strategy(name=f"tradeoff_{label}", fixed_routes=names))
        m = P.metrics(ctx, net)
        row = {"plan": label, "curve_point": key} | {k: m.get(k) for k in PLAN_KEYS}
        row["routes_per_station"] = round(m["routes"] / max(m["stations_with_routes"], 1), 2)
        row["build_s"] = round(time.perf_counter() - t0, 1)
        out.append(row)
        print(json.dumps(row, ensure_ascii=False), flush=True)
        (OUT / "plans").mkdir(parents=True, exist_ok=True)
        (OUT / "plans" / f"{label}.json").write_text(json.dumps(row | {"routes_list": list(names)},
                                                                 ensure_ascii=False, indent=1), encoding="utf-8")
    return out


# ---------- 図と要約 ----------

def figure(pts: pd.DataFrame, plans: list[dict], path=IMG) -> None:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    import matplotlib.ticker  # noqa: F401
    fr = pts[pts.point != "current_plan"].sort_values("newly_served")
    cur = pts[pts.point == "current_plan"].iloc[0]
    fig, ax = plt.subplots(figsize=(9, 5.6), dpi=160)
    ax.plot(fr.newly_served / 1e3, fr.riders_min_service_split, "-o", color="#1f5f8b", lw=2.2, ms=6,
            label="Best possible trade-off (ILP, ε-constraint)")
    ax.scatter([cur.newly_served / 1e3], [cur.riders_min_service_split], s=180, marker="*", color="#d1495b",
               zorder=5, label="Our plan: most riders within 0.25% of max coverage")
    ax.annotate("Our plan", (cur.newly_served / 1e3, cur.riders_min_service_split), textcoords="offset points",
                xytext=(-12, 4), ha="right", fontsize=10.5, color="#d1495b", weight="bold")
    labels = {"cover_max": ("Max coverage", -10, 8), "riders_max": ("Max ridership", 10, -18)}
    for p in plans:
        if p["plan"] == "knee":
            labels[p["curve_point"]] = ("Knee", -10, -14)
    for key, (txt, dx, dy) in labels.items():
        r = fr[fr.point == key].iloc[0]
        ax.annotate(txt, (r.newly_served / 1e3, r.riders_min_service_split), textcoords="offset points",
                    xytext=(dx, dy), ha="right" if dx < 0 else "left", fontsize=10, color="#333")
    ax.yaxis.set_major_formatter(matplotlib.ticker.StrMethodFormatter("{x:,.0f}"))
    ax.set_xlabel("People newly within 400 m of a bus stop (thousands)", fontsize=11)
    ax.set_ylabel("Estimated riders per day at the 20-min base service", fontsize=11)
    ax.set_title("Coverage vs ridership: same 300-bus base budget, same candidates", fontsize=13, loc="left")
    ax.grid(alpha=0.3)
    for s in ("top", "right"):
        ax.spines[s].set_visible(False)
    if plans:
        lines = [f"{p['plan'].replace('_', ' ')}: {p['people_newly_served']:,} people, "
                 f"{p['riders_daily_total_mid']:,} riders/day, rider-weighted wait {p['mean_wait_riders_min']} min"
                 for p in plans]
        ax.text(0.01, 0.02, "Full plans (500 buses, riders re-estimated):\n" + "\n".join(lines),
                transform=ax.transAxes, fontsize=8.5, va="bottom", color="#444",
                bbox={"facecolor": "white", "alpha": 0.85, "edgecolor": "#ccc"})
    ax.legend(loc="center left", fontsize=9.5, frameon=False)
    fig.tight_layout()
    path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(path)
    plt.close(fig)


def production_plan(path=C.RESULTS / "p4" / "feeder_summary.json") -> dict | None:
    """本番の計画（results/p4/feeder_summary.json）を、3 点の計画と同じ形にする。"""
    if not path.exists():
        return None
    m = json.loads(path.read_text(encoding="utf-8"))
    row = {"plan": "our plan", "curve_point": "current_plan"} | {k: m.get(k) for k in PLAN_KEYS}
    row["routes_per_station"] = round(m["routes"] / max(m["stations_with_routes"], 1), 2)
    return row


def write_summary(pts: list[dict], d: dict | None = None) -> dict:
    prod = production_plan()
    plans = [prod] if prod else []
    for label in PLAN_POINTS:
        f = OUT / "plans" / f"{label}.json"
        if f.exists():
            plans.append({k: v for k, v in json.loads(f.read_text(encoding="utf-8")).items() if k != "routes_list"})
    for p in plans:
        p["walker"] = walker_split(p["floor_buses"], p["demand_buses"])
    df = pd.DataFrame(pts)
    figure(df, plans)
    cur = df[df.point == "current_plan"].iloc[0]
    s = {"method": "epsilon-constraint on the production budgeted max-coverage ILP (tsh.p4_tradeoff)",
         "riders_definition": "riders/day at the minimum service (c_r buses all day), existing transfers + induced "
                              "(mid); 'split' = production cover_weights accounting, 'ilp' = ILP accounting "
                              "(each group of cells "
                              "with the same covering routes counted for its best chosen route)",
         "budget_buses": int(d["budget"]) if d else 300,
         "cell_set_mismatch_ilp_vs_riders": d.get("cell_set_mismatch") if d else None,
         "points": [{k: v for k, v in p.items() if k != "routes_list"} for p in pts], "full_plans": plans,
         "current_plan_position": float(cur.ridership_position)}
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "summary.json").write_text(json.dumps(s, ensure_ascii=False, indent=1, default=float), encoding="utf-8")
    return s


def main(argv: list[str]) -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    cmd = argv[0] if argv else "curve"
    OUT.mkdir(parents=True, exist_ok=True)
    if cmd == "dump":
        dump()
        return
    if cmd == "curve":
        inst, meta, d = load_instance()
        pts = curve(inst, meta)
        (OUT / "points.json").write_text(json.dumps(pts, ensure_ascii=False, indent=1, default=float),
                                         encoding="utf-8")
        pd.DataFrame(pts).drop(columns="routes_list").to_csv(OUT / "tradeoff.csv", index=False)
        write_summary(pts, d)
        return
    pts = json.loads((OUT / "points.json").read_text(encoding="utf-8"))
    if cmd == "plans":
        run_plans(pts)
    if cmd in ("plans", "figure"):
        with open(DUMP, "rb") as f:
            d = pickle.load(f)
        write_summary(pts, d)
        return
    raise SystemExit(f"知らないコマンド: {cmd}")


if __name__ == "__main__":
    main(sys.argv[1:])
