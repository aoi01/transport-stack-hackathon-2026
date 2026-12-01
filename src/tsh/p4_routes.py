"""問題4: フィーダー路線の候補を作り、カバーする人の多い順に選ぶ。

座標は UTM 43N（メートル）。
  1. 駅の START_RADIUS_M 以内にある「使ってよい道」（tsh.p4_roads）の交差点を出発点にする。無ければその駅は不可
  2. 使ってよい道だけで、道のり MIN_M〜MAX_M の行き先を候補にする（往復の路線。長さは片道 ≤ 7 km）
     行き先は「既存のバス停から遠く、人の多いところ」の近くの交差点から選ぶ
  3. 道に沿って STOP_SPACING_M ごとにバス停を置き、WALK_M 以内に住む人をその路線がカバーする人とする。
     既存のバス停から WALK_M 以内の人（served）は新しくカバーした人に数えない
  4. 既存のバス路線と道のりの MAX_OVERLAP 以上重なる候補は外す（要項「今の路線をなぞるだけの路線は避ける」）
  5. 駅ごとに、新しくカバーする人が最も増える路線から MAX_ROUTES 本まで選ぶ（貪欲法。被覆の最大化は
     劣モジュラなので、貪欲法は最適の (1 − 1/e) ≈ 63% 以上を保証する）
"""
from __future__ import annotations

import networkx as nx
import numpy as np
import pandas as pd
from scipy.spatial import cKDTree

START_RADIUS_M = 300
MIN_M = 1500
MAX_M = 7000
STOP_SPACING_M = 400
WALK_M = 400
MAX_OVERLAP = 0.5
MAX_ROUTES = 3


def stops_along(xy: np.ndarray, spacing_m: float = STOP_SPACING_M) -> np.ndarray:
    """折れ線 xy（n × 2）に沿って spacing_m ごとの点（始点と終点を含む）。"""
    seg = np.hypot(*np.diff(xy, axis=0).T)
    cum = np.r_[0.0, np.cumsum(seg)]
    marks = np.r_[np.arange(0.0, cum[-1], spacing_m), cum[-1]]
    return np.c_[np.interp(marks, cum, xy[:, 0]), np.interp(marks, cum, xy[:, 1])]


def covered(pop: pd.DataFrame, stops: np.ndarray, radius_m: float = WALK_M) -> np.ndarray:
    """人口のマス（x, y）のうち、どれかのバス停から radius_m 以内のもの。"""
    tree = cKDTree(stops)
    d, _ = tree.query(np.c_[pop.x.to_numpy(), pop.y.to_numpy()], k=1)
    return d <= radius_m


def new_people(pop: pd.DataFrame, mask: np.ndarray) -> float:
    """mask のうち、まだバスの無い（served でない）人の数。"""
    return float(pop["pop"].to_numpy()[mask & ~pop.served.to_numpy()].sum())


def greedy(pop: pd.DataFrame, masks: list[np.ndarray], max_routes: int = MAX_ROUTES) -> list[int]:
    """新しくカバーする人が最も増える候補から順に選ぶ。増えなくなったら止める。"""
    done = pop.served.to_numpy().copy()
    w = pop["pop"].to_numpy()
    chosen: list[int] = []
    for _ in range(max_routes):
        gains = [(-1.0 if i in chosen else float(w[m & ~done].sum())) for i, m in enumerate(masks)]
        best = int(np.argmax(gains)) if gains else -1
        if best < 0 or gains[best] <= 0:
            break
        chosen.append(best)
        done |= masks[best]
    return chosen


def overlap_share(lengths: np.ndarray, on_bus: np.ndarray) -> float:
    total = float(np.sum(lengths))
    return float(np.sum(lengths[on_bus]) / total) if total > 0 else 0.0


def copy_share(lengths: np.ndarray, routes_on_edge: list[set]) -> float:
    """候補の道のりのうち、いちばん似た既存の 1 路線と同じ道を通る割合。
    広い道にはたいてい何かのバスが走っているので「どれかのバスと重なる割合」では候補がほとんど残らない。
    要項が避けたいのは「今の路線をなぞるだけの路線」なので、1 路線との重なりで判断する。"""
    total = float(np.sum(lengths))
    if total <= 0:
        return 0.0
    shared: dict = {}
    for length, rs in zip(lengths, routes_on_edge, strict=True):
        for r in rs:
            shared[r] = shared.get(r, 0.0) + float(length)
    return max(shared.values(), default=0.0) / total


def path_length(g: nx.Graph, path: list) -> float:
    return float(sum(g[a][b]["length"] if not g.is_multigraph() else min(d["length"] for d in g[a][b].values())
                     for a, b in zip(path[:-1], path[1:], strict=True)))


def candidate_paths(g: nx.Graph, origin, max_m: float = MAX_M, min_m: float = MIN_M,
                    targets: list | None = None) -> list[list]:
    """origin から、道のり min_m〜max_m の targets への最短経路（往復の路線の片道）。"""
    dist, paths = nx.single_source_dijkstra(g, origin, cutoff=max_m, weight="length")
    want = targets if targets is not None else list(dist)
    return [paths[t] for t in want if t in dist and min_m <= dist[t] <= max_m]


def candidate_loops(g: nx.Graph, origin, targets: list, max_m: float = MAX_M, min_m: float = 3000.0,
                    max_pairs: int = 60) -> list[list]:
    """駅 → 行き先 a → 行き先 b → 駅 と回る循環の路線（1 周 min_m〜max_m）。同じ道を戻る部分があってもよい。
    行き先の組は、駅からの道のりの短い順に max_pairs 組まで試す。"""
    d0, p0 = nx.single_source_dijkstra(g, origin, cutoff=max_m, weight="length")
    ts = [t for t in targets if t in d0 and t != origin]
    out = []
    tried = 0
    for i, a in enumerate(ts):
        da, pa = nx.single_source_dijkstra(g, a, cutoff=max_m - d0[a], weight="length")
        for b in ts[i + 1:]:
            if b not in da or tried >= max_pairs:
                continue
            tried += 1
            total = d0[a] + da[b] + d0[b]
            if min_m <= total <= max_m:
                out.append(p0[a] + pa[b][1:] + list(reversed(p0[b]))[1:])
    return out
