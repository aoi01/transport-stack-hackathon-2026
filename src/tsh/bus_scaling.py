"""問題5（バス側）: 電子乗車券（全乗車の約 2〜4%）を全乗客に引き伸ばす、路線ごとの拡大係数。

なぜ一律の係数ではだめか（experiments/p5_bus_scaling/explore.py、学習 10/18〜24）:
  - ブリーフの捕捉率 3.5%（係数 28.6）では、1 日の乗車人数が公表値（414 万人）の 0.61 倍にしかならない。
  - 公表値に合わせた一律の係数（46.6）では、平日のマス（券 10 枚以上）の 17% が 1 台 100 人を超える。
  - つまり電子乗車券の比率は路線によって大きく違う（1 便あたりの券: GPS のある DTC 路線 1.6 人、時刻表で
    代用した路線 0.8 人、非 AC 2.0 人、AC 1.4 人）。券の多い路線を一律に引き伸ばすと、ありえない人数になる。

モデル（1 つの寄せの強さ λ で、2 つの極端の間を取る）:
  路線 r の 1 便あたりの電子乗車券の乗車 o_r（便の少ない路線は事前の便数 prior_trips で全体の平均 ō に寄せる）
  本当の 1 便あたりの乗車 B_r ∝ ō · (o_r / ō)^λ
    λ = 1: 本当の乗車は券に比例（一律の捕捉率。いまの crowding.EXPANSION と同じ形）
    λ = 0: どの路線の便も同じくらい乗っている（券は路線の中の形だけに使う）
  係数 f_r = B_r / o_r。全路線の「券の人数 × f_r」の合計が total_boardings（公表値）に合うように全体を合わせる。

結果（experiments/p5_bus_scaling/lambda_grid.py、2026-12-01）: 全体を公表値に合わせると、どの λ でも平日のマス
  （券 10 枚以上）の 13〜21% が 1 台 100 人を超えた（λ=0 で 13.0%、λ=1 で 20.5%）。路線の間の比率の違いは主な原因
  ではなく、路線の中の朝夕のピークの区間が上限を超える。公表値（2023 年）が 2026 年 10 月より多い、詰め込みの
  上限 100 人が低い、時間帯で券の比率が違う、のどれかで、手元のデータでは決められない。λ は選ばず、全体の量を
  ブリーフの捕捉率 3〜4% から公表値までの幅で示す。路線ごとの本当の乗車（ETM）が手に入れば、この関数で係数を決める。

前提（技術ノートに書く）:
  - 公表値は 2023 年の DTC + クラスターバスの 1 日 414 万人（tsh.validate_p2.OFFICIAL_DAILY_RIDERS）。
    2026 年の値は無い。
  - 路線の中（区間・時間帯）での電子乗車券の比率は同じとみなす。時間帯による偏りは扱っていない。
  - ブリーフが渡すと書いている ETM（車掌の端末）のデータがあれば、路線ごとの本当の乗車で係数を直接決められる。
"""
from __future__ import annotations

import pandas as pd

DEFAULT_PRIOR_TRIPS = 20.0


def route_factors(routes: pd.DataFrame, total_boardings: float, lam: float,
                  prior_trips: float = DEFAULT_PRIOR_TRIPS) -> pd.Series:
    """路線ごとの拡大係数（index: route_id）。

    routes: route_id, pax（電子乗車券の乗車人数）, trips（同じ期間に走った便数）
    total_boardings: 引き伸ばした後の乗車人数の合計（routes と同じ期間・同じ範囲）
    lam: 寄せの強さ（0〜1）。1 で一律の係数、0 で 1 便あたりの乗車が全路線で同じ
    prior_trips: 便の少ない路線の比率を全体の平均に寄せるための事前の便数（0 で寄せない）
    """
    if not 0.0 <= lam <= 1.0:
        raise ValueError(f"lam は 0〜1: {lam}")
    if not total_boardings > 0:
        raise ValueError(f"total_boardings は正: {total_boardings}")
    r = routes.groupby("route_id")[["pax", "trips"]].sum()
    if (r.trips <= 0).any() or (r.pax < 0).any():
        raise ValueError("trips は正、pax は 0 以上")
    mean_rate = r.pax.sum() / r.trips.sum()
    rate = (r.pax + prior_trips * mean_rate) / (r.trips + prior_trips)
    true_per_trip = mean_rate * (rate / mean_rate) ** lam
    factor = true_per_trip / rate
    scale = total_boardings / float((r.pax * factor).sum())
    return (factor * scale).rename("factor")


def apply_factors(cells: pd.DataFrame, factors: pd.Series) -> pd.DataFrame:
    """マス（route_id, sample_per_trip）に路線の係数を掛けて車内人数 load にする。
    係数の無い路線は、係数の平均を使う。"""
    f = cells.route_id.map(factors).fillna(float(factors.mean()))
    return cells.assign(factor=f.to_numpy(), load=(cells.sample_per_trip * f).to_numpy())
