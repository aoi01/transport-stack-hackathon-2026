"""既存バス路線の EV 化シミュレータ: 1 台の車が 1 日に走る便のつながり（仕業）を、時刻表から見積もる。

車ごとの 1 日の動き（どの便のあとにどの便を走るか）は GTFS に block_id が入っていればそれを使う
（GTFS の trips.txt の block_id: https://gtfs.org/documentation/schedule/reference/#tripstxt ）。
入っていないフィードが多いので、そのときは次の決まりで見積もる（実際の仕業ではない。アプリにも「見積もり」と出す）:

  便を発車の早い順に見て、その便に使う車を次の順で決める（営業所ごとに分けて行う）。
    1. 同じ終点で待っている車（折り返し時間 min_layover 以上、待ち return_gap 未満）のうち、着いたのがいちばん遅い車
    2. max_deadhead_km 以内の別の終点で待っていて、回送して間に合う車のうち、回送がいちばん短い車
    3. 営業所に戻って出直せる車（終点 → 営業所 → 始発の回送と depot_min_dwell が待ち時間に収まる）のうち、
       いちばん長く休んでいる車
    4. 同じ終点で return_gap 以上待っている車（営業所に戻れないほど遠い終点）
    5. どれも無ければ、営業所から新しい車を出す
  こうすると、朝夕のラッシュだけ走る車・昼に営業所へ戻る車・1 日じゅう走る車に分かれる。台数は、同じ終点での
  折り返しだけを考えた最小の台数に近くなる。
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

TRIP, DEADHEAD, PULL_OUT, PULL_IN = 0, 1, 2, 3


@dataclass
class Params:
    min_layover: float = 3.0         # 折り返しに要る時間の下限（分）
    deadhead_kmh: float = 18.0       # 回送の速さ（km/h）。市街地の路線バスの表定速度より少し速い程度
    max_deadhead_km: float = 4.0     # 終点から別の終点へ回送してつなぐ距離の上限（km）
    return_gap: float = 120.0        # 次の便までこれ以上あくなら営業所へ戻る（分）
    depot_min_dwell: float = 20.0    # 営業所へ戻ったとき、そこにいる時間の下限（分）
    lead: float = 3.0                # 出庫の回送は、始発の発車のこの分前に着く
    lag: float = 2.0                 # 入庫の回送は、終着のこの分後に出る


def cluster_terminals(stop_ids: list[str], x: np.ndarray, y: np.ndarray, weight: np.ndarray, names: list[str],
                      link: float = 200.0) -> tuple[dict[str, int], pd.DataFrame]:
    """始発・終着に使われる停留所を、link（m）以内のものどうしで 1 つの「終点」にまとめる。

    返り値: (stop_id → 終点の番号, 終点の表（列 name, x, y, uses）)。名前は便数のいちばん多い停留所の名前、位置は便数の重みつき平均。"""
    from scipy.sparse import csr_matrix
    from scipy.sparse.csgraph import connected_components
    from scipy.spatial import cKDTree
    n = len(stop_ids)
    if n == 0:
        return {}, pd.DataFrame(columns=["name", "x", "y", "uses"])
    pairs = cKDTree(np.c_[x, y]).query_pairs(link, output_type="ndarray")
    g = csr_matrix((np.ones(len(pairs)), (pairs[:, 0], pairs[:, 1])), shape=(n, n)) if len(pairs) else csr_matrix((n, n))
    _, lab = connected_components(g, directed=False)
    # 番号を使用回数の多い順に付け直す
    use = pd.Series(weight).groupby(lab).sum().sort_values(ascending=False, kind="stable")
    remap = {int(old): new for new, old in enumerate(use.index)}
    lab = np.array([remap[int(v)] for v in lab])
    rows = []
    for t in range(len(remap)):
        m = np.flatnonzero(lab == t)
        w = np.maximum(weight[m], 1e-9)
        by_name = pd.Series(w).groupby([names[i] for i in m]).sum()
        rows.append({"name": by_name.idxmax(), "x": float(np.average(x[m], weights=w)),
                     "y": float(np.average(y[m], weights=w)), "uses": float(weight[m].sum())})
    return {sid: int(t) for sid, t in zip(stop_ids, lab)}, pd.DataFrame(rows)


def chain(trips: pd.DataFrame, term_km: np.ndarray, depot_km_out: np.ndarray | None, depot_km_in: np.ndarray | None,
          P: Params = Params()) -> list[list[tuple[int, str]]]:
    """1 つの営業所の便を車に割り当てる。

    trips の列: dep, arr（分）, t_from, t_to（終点の番号）。添字はそのまま便の番号として返す。
    term_km[i, j] は終点 i → j の道のり（km）。depot_km_out[i] は営業所 → 終点 i、depot_km_in[i] は終点 i → 営業所（無ければ None）。
    返り値: 車ごとの [(便の番号, つなぎ方)] の列。つなぎ方は "new"（出庫）、"same"（同じ終点で折り返し）、
    "dh"（別の終点へ回送）、"depot"（営業所に戻って出直し）、"stay"（同じ終点で長く待つ）。"""
    order = trips.sort_values(["dep", "arr"], kind="stable")
    veh: list[list[tuple[int, str]]] = []
    free_at: list[float] = []        # 車が最後の便を終えた時刻
    at: list[int] = []               # そのときの終点
    idle: dict[int, list[int]] = {}  # 終点 → そこで待っている車
    near: dict[int, np.ndarray] = {}
    for idx, r in zip(order.index, order.itertuples()):
        a, dep = int(r.t_from), float(r.dep)
        best, how = -1, "new"
        here = [v for v in idle.get(a, []) if free_at[v] + P.min_layover <= dep]
        short = [v for v in here if dep - free_at[v] < P.return_gap]
        if short:
            best, how = max(short, key=lambda v: free_at[v]), "same"
        if best < 0 and P.max_deadhead_km > 0:
            if a not in near:
                near[a] = np.flatnonzero((term_km[:, a] <= P.max_deadhead_km) & (np.arange(len(term_km)) != a))
            cand = []
            for b in near[a]:
                for v in idle.get(int(b), []):
                    gap = dep - free_at[v]
                    if gap < P.return_gap and gap >= term_km[b, a] / P.deadhead_kmh * 60 + P.min_layover:
                        cand.append((term_km[b, a], -free_at[v], v))
            if cand:
                best, how = min(cand)[2], "dh"
        if best < 0 and depot_km_out is not None and depot_km_in is not None:
            cand = []
            for v in range(len(veh)):
                need = (depot_km_in[at[v]] + depot_km_out[a]) / P.deadhead_kmh * 60 + P.depot_min_dwell + P.lag + P.lead
                if dep - free_at[v] >= max(need, P.return_gap if at[v] == a else 0.0):
                    cand.append((free_at[v], v))
            if cand:
                best, how = min(cand)[1], "depot"
        if best < 0 and here:
            best, how = max(here, key=lambda v: free_at[v]), "stay"
        if best < 0:
            best = len(veh)
            veh.append([])
            free_at.append(0.0)
            at.append(a)
        else:
            idle[at[best]].remove(best)
        veh[best].append((idx, how))
        free_at[best], at[best] = float(r.arr), int(r.t_to)
        idle.setdefault(int(r.t_to), []).append(best)
    return veh


def chain_from_block_ids(trips: pd.DataFrame, depot_km_out: np.ndarray | None, depot_km_in: np.ndarray | None,
                         P: Params = Params()) -> list[list[tuple[int, str]]]:
    """GTFS の block_id があるとき: 同じ block_id の便を発車順に並べるだけ。つなぎ方は時間と場所から決める。"""
    veh = []
    for _, g in trips.sort_values(["dep", "arr"], kind="stable").groupby("block_id", sort=False):
        seq, prev = [], None
        for idx, r in zip(g.index, g.itertuples()):
            if prev is None:
                how = "new"
            else:
                gap = float(r.dep) - float(prev.arr)
                can_depot = depot_km_out is not None and depot_km_in is not None and gap >= (
                    (depot_km_in[int(prev.t_to)] + depot_km_out[int(r.t_from)]) / P.deadhead_kmh * 60
                    + P.depot_min_dwell + P.lag + P.lead)
                if gap >= P.return_gap and can_depot:
                    how = "depot"
                elif int(prev.t_to) == int(r.t_from):
                    how = "same" if gap < P.return_gap else "stay"
                else:
                    how = "dh"
            seq.append((idx, how))
            prev = r
        veh.append(seq)
    return veh


def legs(seq: list[tuple[int, str]], trips: pd.DataFrame, term_km: np.ndarray, depot_km_out: np.ndarray | None,
         depot_km_in: np.ndarray | None, P: Params = Params()) -> list[list]:
    """車 1 台の 1 日を「区間」の列にする。各区間 [種類, 始まりの分, 終わりの分, km, 経路パターン（便以外は −1）,
    出る終点（営業所は −1）, 着く終点（営業所は −1）]。種類: 0 便、1 終点間の回送、2 出庫の回送、3 入庫の回送。
    入庫と次の出庫のあいだは営業所にいる（昼の充電に使える時間）。"""
    out: list[list] = []
    have_depot = depot_km_out is not None and depot_km_in is not None

    def pull_out(t_arrive: float, term: int) -> None:
        if have_depot:
            km = float(depot_km_out[term])
            out.append([PULL_OUT, t_arrive - km / P.deadhead_kmh * 60, t_arrive, km, -1, -1, term])

    def pull_in(t_leave: float, term: int) -> None:
        if have_depot:
            km = float(depot_km_in[term])
            out.append([PULL_IN, t_leave, t_leave + km / P.deadhead_kmh * 60, km, -1, term, -1])

    prev = None
    for idx, how in seq:
        r = trips.loc[idx]
        a, b = int(r["t_from"]), int(r["t_to"])
        if prev is None:
            pull_out(float(r["dep"]) - P.lead, a)
        elif how == "depot":
            pull_in(float(prev["arr"]) + P.lag, int(prev["t_to"]))
            pull_out(float(r["dep"]) - P.lead, a)
        elif int(prev["t_to"]) != a:
            km = float(term_km[int(prev["t_to"]), a])
            t0 = float(prev["arr"]) + P.lag
            out.append([DEADHEAD, t0, t0 + km / P.deadhead_kmh * 60, km, -1, int(prev["t_to"]), a])
        out.append([TRIP, float(r["dep"]), float(r["arr"]), float(r["km"]), int(r["pattern"]), a, b])
        prev = r
    if prev is not None:
        pull_in(float(prev["arr"]) + P.lag, int(prev["t_to"]))
    return out


def summarize(block_legs: list[list[list]]) -> pd.DataFrame:
    """車ごとの 1 日の要約（走行 km、うち回送、出庫・入庫の時刻、便数、営業所に戻った回数）。"""
    rows = []
    for k, lg in enumerate(block_legs):
        a = np.array([[x[0], x[1], x[2], x[3]] for x in lg], float) if lg else np.zeros((0, 4))
        trip = a[:, 0] == TRIP
        rows.append({"block": k, "km": float(a[:, 3].sum()), "deadhead_km": float(a[~trip, 3].sum()),
                     "start": float(a[:, 1].min()) if len(a) else np.nan, "end": float(a[:, 2].max()) if len(a) else np.nan,
                     "trips": int(trip.sum()), "depot_returns": int(max((a[:, 0] == PULL_IN).sum() - 1, 0))})
    return pd.DataFrame(rows)
