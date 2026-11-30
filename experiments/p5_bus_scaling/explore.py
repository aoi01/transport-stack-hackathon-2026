"""バスの引き伸ばし（電子乗車券 → 全乗客）の倍率を確かめる実験。

問い: 一律の拡大係数 1/0.035 ≈ 28.6 では 1 日の乗車人数が公表値（414 万人）の 0.61 倍にしかならない。
公表値に合わせた係数（≈ 46）は、1 便あたりの人数として物理的にありうるか。

見るもの（学習期間のマス、平日）:
  1. 1 日の電子乗車券の乗車人数、平日/休日
  2. 便数（GPS で見えた DTC の便 + 時刻表で代用した路線の便）と、公表値から逆算した 1 便あたりの乗車人数
  3. 係数ごとの、1 便あたりの車内人数の分布（定員 60・詰め込み 100 を超えるマスの割合）
  4. 電子乗車券の比率の偏りの手がかり: GPS の路線 / 時刻表の路線、AC / 非 AC、時間帯ごとの券の人数 ÷ 便数

使い方（PYTHONPATH=src、TSH_TRAIN / TSH_TEST を作ったデータに合わせる）:
  python experiments/p5_bus_scaling/explore.py
"""
from __future__ import annotations

import json
import sys

import pandas as pd

from tsh import common as C
from tsh import crowding as K
from tsh.validate_p2 import OFFICIAL_DAILY_RIDERS

FACTORS = {"brief_4%": 1 / 0.04, "brief_3.5%": 1 / 0.035, "brief_3%": 1 / 0.03}


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    tk = K.build_tickets()
    days = set(C.TRAIN_DAYS) | set(C.TEST_DAYS)
    # 1. 1 日の乗車人数（全券。照合できなかった券も乗車には数える）
    daily = tk.groupby("date").pax.sum()
    daily_all = float(daily.mean())
    share_official = daily_all / OFFICIAL_DAILY_RIDERS
    factors = FACTORS | {"official": 1 / share_official}
    out: dict = {
        "e_ticket_boardings_per_day": round(daily_all),
        "weekday_vs_weekend": {k: round(float(v)) for k, v in
                               daily.groupby(lambda d: C.day_type(d)).mean().items()},
        "share_of_official_%": round(share_official * 100, 2),
        "factors": {k: round(v, 1) for k, v in factors.items()},
    }
    # 2. 便数と 1 便あたりの乗車人数
    a = pd.read_parquet(C.PROCESSED / "train" / "crowding.parquet")
    trips, sched = K.trips_per_hour(C.TRAIN_DAYS)
    gps_trips_day = trips.groupby("date").trips.sum().mean()
    sched_day = sched.sched_trips.sum()
    out["trips_per_day"] = {"gps_dtc": round(float(gps_trips_day)), "gtfs_timetable_all": int(sched_day)}
    out["official_boardings_per_timetable_trip"] = round(OFFICIAL_DAILY_RIDERS / sched_day, 1)
    # 3. 係数ごとの 1 便あたりの車内人数（平日、券 10 枚以上のマス）
    w = a[(a.day_type == "weekday") & (a.n_tickets >= 10)]
    dist = {}
    for name, f in factors.items():
        load = w.sample_per_trip * f
        peak = load[w.hr.between(8, 10)]
        dist[name] = {
            "median": round(float(load.median()), 1), "p90": round(float(load.quantile(.9)), 1),
            "over_60_%": round(float((load > K.COMFORT).mean() * 100), 1),
            "over_100_%": round(float((load > K.CRUSH).mean() * 100), 2),
            "peak_8_10_median": round(float(peak.median()), 1),
            "peak_8_10_over_100_%": round(float((peak > K.CRUSH).mean() * 100), 2),
        }
    out["load_by_factor_weekday_cells_n>=10"] = dist
    out["cells_used"] = int(len(w))
    # 4. 偏りの手がかり: 券の人数 / 便数（1 便あたりの標本の人数。区間で重複しないよう路線 × 時間帯の乗車で数える）
    t = tk[(tk.j > tk.i) & tk.date.isin(set(C.TRAIN_DAYS)) & (tk.day_type == "weekday")]
    board = t.groupby(["route_id", "hr"]).pax.sum().rename("pax").reset_index()
    tr = a[a.day_type == "weekday"].drop_duplicates(["route_id", "hr"])[["route_id", "hr", "trips_total", "trips_src"]]
    b = board.merge(tr, on=["route_id", "hr"])
    ac = t.groupby("route_id").is_ac.agg(lambda s: str(s.iloc[0]).lower() == "true").rename("ac")
    b = b.merge(ac, left_on="route_id", right_index=True, how="left")
    grp = {}
    for col in ("trips_src", "ac"):
        g = b.groupby(col).agg(pax=("pax", "sum"), trips=("trips_total", "sum"))
        grp[col] = {str(k): round(float(v), 3) for k, v in (g.pax / g.trips).items()}
    hb = b.assign(band=pd.cut(b.hr, [-1, 6, 10, 16, 20, 24], labels=["0-6", "7-10", "11-16", "17-20", "21-23"]))
    g = hb.groupby("band", observed=True).agg(pax=("pax", "sum"), trips=("trips_total", "sum"))
    grp["hour_band"] = {str(k): round(float(v), 3) for k, v in (g.pax / g.trips).items()}
    out["e_ticket_boardings_per_trip"] = grp
    print(json.dumps(out, ensure_ascii=False, indent=1))
    res = C.RESULTS / "p5_bus_scaling_explore.json"
    res.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print("→", res, "| days:", min(days), "〜", max(days))


if __name__ == "__main__":
    main()
