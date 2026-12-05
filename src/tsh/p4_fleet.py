"""問題4: 本数・台数の配分と、電気バスの充電計画。

■ 台数の配分（平方根の法則）
  路線 r の利用者（1 時間あたり）d_r、1 周（往復 + 折り返し）の時間 C_r、1 時間の本数 f_r、全体の台数 N。
  待ち時間の合計 W = Σ d_r / (2 f_r)（平均の待ちは運行間隔の半分）を、台数の制約 Σ f_r C_r = N のもとで最小にする。
  ラグランジュ: d_r / (2 f_r²) = λ C_r  →  f_r = √(d_r / (2λ C_r))、
  台数 N_r = f_r C_r ∝ √(d_r C_r)。
  つまり利用者が 4 倍なら本数は 2 倍（客の少ない路線に高頻度の便を出さない）。運行間隔を [min, max] 分に収め、
  収まらない路線は端に固定して、残りの台数で同じ式を解き直す。台数は整数に丸め、余りは大きい順に配る。

■ 電気バスの仮定（要項 2.1「バスの性能・車庫・充電器は適当に仮定」。計算は tsh.p4_schedule）
  RANGE_KM: 満充電から使える距離（エアコン込み、2 割の余裕を残す）。CONSUMPTION_KWH_PER_KM: 電費。
  充電器 CHARGER_KW は駅の端（折り返し）に置く。夜は車庫で満充電。
"""
from __future__ import annotations

import numpy as np
import pandas as pd

RANGE_KM = 160.0
CONSUMPTION_KWH_PER_KM = 1.0
CHARGER_KW = 120.0
MIN_HEADWAY = 5.0
MAX_HEADWAY = 20.0


def headway_min(buses: int, cycle_min: float) -> float:
    return cycle_min / buses


def allocate_buses(routes: pd.DataFrame, fleet: int, min_headway: float = MIN_HEADWAY,
                   max_headway: float = MAX_HEADWAY) -> pd.Series:
    """路線ごとの台数（routes の並び）。routes: demand（1 時間の利用者）, cycle_min（1 周の分）。"""
    d = routes.demand.to_numpy(float)
    c = routes.cycle_min.to_numpy(float)
    lo = np.ceil(c / max_headway)            # 間隔を max_headway 以下にするのに要る台数
    hi = np.floor(c / min_headway)           # 間隔を min_headway より短くしない上限
    if lo.sum() > fleet:
        raise ValueError(f"最低限の運行（{max_headway} 分間隔）に {int(lo.sum())} 台要るが、台数は {fleet}")
    w = np.sqrt(np.maximum(d, 1e-9) * c)
    fixed = np.full(len(d), np.nan)
    share = lo.copy()
    for _ in range(len(d) + 1):
        free = np.isnan(fixed)
        if not free.any():
            break
        left = fleet - np.nansum(fixed)
        share = np.where(free, w / w[free].sum() * left, fixed)
        over, under = free & (share > hi), free & (share < lo)
        if not over.any() and not under.any():
            break
        fixed[over], fixed[under] = hi[over], lo[under]
    share = np.where(np.isnan(fixed), share, fixed)
    # 端に固定した路線はそのまま。余りは端に固定していない路線に、端数の大きい順に配る（台数は上限なので余ってもよい）
    n = np.floor(share + 1e-9).astype(int)
    rest = int(round(share.sum() - n.sum()))
    for i in np.argsort(-(share - n)):
        if rest <= 0:
            break
        if np.isnan(fixed[i]) and n[i] < hi[i]:
            n[i] += 1
            rest -= 1
    return pd.Series(n, index=routes.index)


def select_routes(routes: pd.DataFrame, budget: int) -> pd.Series:
    """台数の予算の中で、新しくカバーする人 ÷ 最低限の台数 の大きい路線から入れる（ナップサックの貪欲法）。
    routes: new_pop, min_buses（最も長い間隔で走らせるのに要る台数）。入らない路線は飛ばして次を試す。"""
    ratio = routes.new_pop / routes.min_buses.clip(lower=1)
    keep = pd.Series(False, index=routes.index)
    used = 0
    for i in ratio.sort_values(ascending=False, kind="stable").index:
        need = int(routes.min_buses[i])
        if used + need <= budget:
            keep[i] = True
            used += need
    return keep


def select_routes_cover(cands: list[tuple[str, int, np.ndarray]], weights: np.ndarray,
                        budget: int) -> tuple[list[str], dict[str, float]]:
    """路線網全体で、まだカバーされていない人だけを数えながら選ぶ（被覆の貪欲法 + 台数の予算）。
    cands: (路線, 最低限の台数, カバーする人の番号)。weights: 人の重み（もうバスがある人は 0）。
    1 台あたりの新しくカバーする人が最も大きい路線から、予算に入るものを入れる。返り値: 選んだ順と、そのときの増分。"""
    covered = np.zeros(len(weights), bool)
    used, keep, gain = 0, [], {}
    left = list(cands)
    while left:
        best, best_ratio, best_gain = None, 0.0, 0.0
        for c in left:
            name, need, idx = c
            if used + need > budget:
                continue
            g = float(weights[idx[~covered[idx]]].sum())
            if g / max(need, 1) > best_ratio:
                best, best_ratio, best_gain = c, g / max(need, 1), g
        if best is None:
            break
        keep.append(best[0])
        gain[best[0]] = best_gain
        used += best[1]
        covered[best[2]] = True
        left.remove(best)
    return keep, gain
