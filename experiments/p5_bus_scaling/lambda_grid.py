"""路線ごとの拡大係数の寄せの強さ λ を選ぶ実験（tsh.bus_scaling）。

各 λ で、学習期間の電子乗車券から路線の係数を作り（全体は公表値に合わせる）、次を比べる:
  - 平日のマス（券 10 枚以上）で 1 台 60 人・100 人を超える割合、朝ピーク（8〜10 時）の中央値
  - 平日の時間帯別の平均車内人数（朝・昼・夕）: 朝夕のピークが残るか
  - 学習期間の係数を検証期間の券に当てたときの、マスの相関（路線の重みが変わるので λ で変わる）
  - 係数の幅（路線の係数の 10〜90%）
選び方: 1 台 100 人を超えるマスが、ブリーフの捕捉率 3.5% の一律係数（5.5%）以下になる中で、最も大きい λ。

使い方（PYTHONPATH=src、TSH_TRAIN / TSH_TEST / TSH_RESULTS を作ったデータに合わせる）:
  python experiments/p5_bus_scaling/lambda_grid.py
"""
from __future__ import annotations

import json
import sys

import numpy as np
import pandas as pd

from tsh import bus_scaling as S
from tsh import common as C
from tsh import crowding as K
from tsh.validate_p2 import OFFICIAL_DAILY_RIDERS

LAMBDAS = [round(x, 1) for x in np.arange(0.0, 1.01, 0.1)]


def route_table(cells: pd.DataFrame) -> pd.DataFrame:
    """路線ごとの電子乗車券の乗車人数と便数（期間の合計）。乗車は区間で重複しないよう seq の最小で数える。"""
    trips = cells.drop_duplicates(["route_id", "day_type", "hr"]).groupby("route_id").trips_total.sum()
    return trips.rename("trips").reset_index()


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    tk = K.build_tickets()
    tr = pd.read_parquet(C.PROCESSED / "train" / "crowding.parquet")
    te = pd.read_parquet(C.PROCESSED / "test" / "crowding.parquet")
    days = set(C.TRAIN_DAYS)
    t = tk[tk.date.isin(days)]
    matched = t[t.j > t.i]
    # 照合できた券が全券に占める割合だけ、公表値も同じ割合を受け持つとみなす
    share_matched = float(matched.pax.sum() / t.pax.sum())
    total = OFFICIAL_DAILY_RIDERS * len(days) * share_matched
    routes = route_table(tr).merge(matched.groupby("route_id").pax.sum().reset_index(), on="route_id")
    w_tr = tr[(tr.day_type == "weekday") & (tr.n_tickets >= 10)]
    key = ["route_id", "seq", "day_type", "hr"]
    both = tr[key + ["sample_per_trip", "n_tickets"]].merge(
        te[key + ["sample_per_trip"]], on=key, suffixes=("_tr", "_te"))
    both = both[(both.day_type == "weekday") & (both.n_tickets >= 10)]
    rows = []
    for lam in LAMBDAS:
        f = S.route_factors(routes, total_boardings=total, lam=lam)
        load = S.apply_factors(w_tr, f).load
        peak = load[w_tr.hr.between(8, 10)]
        allw = S.apply_factors(tr[tr.day_type == "weekday"], f)
        prof = (allw.load * allw.trips_total).groupby(allw.hr).sum() / allw.trips_total.groupby(allw.hr).sum()
        a = S.apply_factors(both.rename(columns={"sample_per_trip_tr": "sample_per_trip"}), f).load
        b = S.apply_factors(both.rename(columns={"sample_per_trip_te": "sample_per_trip"}), f).load
        rows.append({
            "lambda": lam,
            "over_60_%": round(float((load > K.COMFORT).mean() * 100), 1),
            "over_100_%": round(float((load > K.CRUSH).mean() * 100), 2),
            "peak_8_10_median": round(float(peak.median()), 1),
            "profile_am_8_10": round(float(prof.loc[8:10].mean()), 1),
            "profile_mid_12_15": round(float(prof.loc[12:15].mean()), 1),
            "profile_pm_17_20": round(float(prof.loc[17:20].mean()), 1),
            "train_vs_test_pearson": round(float(np.corrcoef(a, b)[0, 1]), 3),
            "factor_p10": round(float(f.quantile(.1)), 1), "factor_median": round(float(f.median()), 1),
            "factor_p90": round(float(f.quantile(.9)), 1),
        })
    df = pd.DataFrame(rows)
    uniform = (w_tr.sample_per_trip * K.EXPANSION > K.CRUSH).mean() * 100
    ok = df[df["over_100_%"] <= uniform]
    chosen = float(ok["lambda"].max()) if len(ok) else None   # 条件を満たす λ が無ければ選ばない
    out = {"total_boardings_period": round(total), "share_matched_tickets": round(share_matched, 3),
           "uniform_3.5%_over_100_%": round(float(uniform), 2), "chosen_lambda": chosen,
           "grid": df.to_dict(orient="records")}
    print(df.to_string(index=False))
    print("一律 3.5% の 100 人超:", round(float(uniform), 2), "% → 選んだ λ:", chosen)
    (C.RESULTS / "p5_bus_scaling_lambda.json").write_text(json.dumps(out, ensure_ascii=False, indent=1),
                                                         encoding="utf-8")


if __name__ == "__main__":
    main()
