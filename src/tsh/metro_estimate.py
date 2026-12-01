"""問題5（メトロ）: 駅の入場・出場の数から、区間 × 向き × 時間帯の車内人数を推定する。

材料（data/raw、コミットしない）:
  - metro_footfall/stationwise-hourly-entry-exit-february-2024.xlsx: 駅 × 日 × 時の入場・出場、2024-09〜2025-02
    （ファイル名は 2024 年 2 月だが中身は 6 か月分）。Index のシートに駅の略号
  - metro_od/OD-Flow-Apr-23.csv: 駅 × 駅の月間の人数（2023 年 4 月、略号）
  - metro_gtfs: DMRC の GTFS（路線、駅の順、時刻表）

手順:
  1. 平日（土日と祝日を除く）の駅 × 時の入場・出場の平均（weekday_margins）
  2. 月間の駅 × 駅の人数を種にする（seed_matrix）。2023 年 4 月より後に開業した駅は種が 0 なので、
     入場 × 出場に比例するごく小さい値（全体の floor_share）を足して、どの組にも少し流れるようにする
  3. 時ごとに、種を入場（行）・出場（列）に合わせる（反復比例法、tsh.metro.ipf）。
     入場と同じ時の出場に合わせる（移動の多くは 1 時間以内。次の時にずれる分は無視）
  4. 複数の経路に振り分けて区間に乗せる（tsh.metro.Network、ALTERNATIVES 本まで）
  5. 本数で割って 1 列車あたり、定員で割って混み具合（tsh.metro.per_train）

検証（validate）: 入場と出場の合計、時間帯の形、ブルー線の Rajiv Chowk〜Noida の向きの逆転（ブリーフの例）。

使い方: python -m tsh.metro_estimate → data/processed_v2/p5/metro_segments.parquet、results/p5_metro/*
"""
from __future__ import annotations

import json
import sys
from datetime import date

import numpy as np
import pandas as pd

from . import common as C
from . import metro as M
from . import metro_data as D
from . import p5_output as P

FOOTFALL = C.ROOT / "data/raw/metro_footfall/stationwise-hourly-entry-exit-february-2024.xlsx"
FOOTFALL_CACHE = C.ROOT / "data/raw/metro_footfall/footfall_long.parquet"
OD_FILE = C.ROOT / "data/raw/metro_od/OD-Flow-Apr-23.csv"
RESULTS = C.RESULTS / "p5_metro"
FLOOR_SHARE = 0.01
# 2024-09〜2025-02 の全国・デリーの祝日（平日の平均から外す）
HOLIDAYS = {date(2024, 10, 2), date(2024, 10, 12), date(2024, 10, 31), date(2024, 11, 15),
            date(2024, 12, 25), date(2025, 1, 26), date(2025, 2, 26)}
HOURS = list(range(5, 24))


def weekday_margins(footfall: pd.DataFrame, stations: list[int],
                    holidays: set[date] = HOLIDAYS) -> tuple[pd.DataFrame, pd.DataFrame]:
    """平日の駅 × 時の入場・出場の 1 日あたりの平均。footfall: date, stop_id, kind, hour, count。
    返り値: (入場, 出場)。どちらも index = 時（0〜23）、columns = stations。"""
    d = pd.to_datetime(footfall.date)
    wk = footfall[(d.dt.day_of_week < 5) & ~footfall.date.isin(holidays)]
    ndays = wk.date.nunique()
    out = []
    for kind in ("entry", "exit"):
        x = wk[wk.kind == kind].groupby(["hour", "stop_id"])["count"].sum().unstack(fill_value=0.0)
        out.append(x.reindex(index=range(24), columns=stations, fill_value=0.0) / max(ndays, 1))
    return out[0], out[1]


def seed_matrix(od: pd.DataFrame, stations: list[int], floor_share: float = FLOOR_SHARE) -> np.ndarray:
    """駅 × 駅の種（od: o, d, trips。駅は stations の ID）。floor_share > 0 なら、行の和 × 列の和に比例する
    全体の floor_share 分を足す（種が 0 の新しい駅にも流れるように）。同じ駅どうしは 0。"""
    pos = {s: i for i, s in enumerate(stations)}
    n = len(stations)
    seed = np.zeros((n, n))
    ok = od.o.isin(pos) & od.d.isin(pos)
    np.add.at(seed, (od.o[ok].map(pos).to_numpy(), od.d[ok].map(pos).to_numpy()), od.trips[ok].to_numpy())
    np.fill_diagonal(seed, 0.0)
    if floor_share > 0 and seed.sum() > 0:
        r, c = seed.sum(axis=1) + 1.0, seed.sum(axis=0) + 1.0
        g = np.outer(r, c)
        np.fill_diagonal(g, 0.0)
        seed = seed + g / g.sum() * seed.sum() * floor_share
    return seed


def estimate_hour(net: M.Network, seed: np.ndarray, entries: pd.Series,
                  exits: pd.Series) -> tuple[pd.DataFrame, np.ndarray]:
    """1 時間分: 種を入場・出場に合わせ（反復比例法）、区間に乗せる。返り値: (区間の人数, 駅 × 駅)。"""
    st = net.stations
    od = M.ipf(seed, entries.reindex(st, fill_value=0.0).to_numpy(), exits.reindex(st, fill_value=0.0).to_numpy())
    seg = net.assign(pd.DataFrame(od, index=st, columns=st))
    return seg, od


def direction_flip(seg: pd.DataFrame, line: str, a: int, b: int,
                   am: tuple[int, ...] = (8, 9, 10), pm: tuple[int, ...] = (17, 18, 19)) -> dict:
    """路線の駅 a〜b の間の区間で、朝と夕の向きごとの平均の人数。夕に混む向きが逆になるか。
    seg: line, from_stop, to_stop, hour, load。a → b の向きの区間は、a に近い側から b に向かう区間。"""
    x = seg[seg.line == line]

    def mean(hours, f, t):
        y = x[x.hour.isin(hours) & (x.from_stop == f) & (x.to_stop == t)]
        return float(y.load.mean()) if len(y) else 0.0

    r = {"am_a_to_b": mean(am, a, b), "am_b_to_a": mean(am, b, a),
         "pm_a_to_b": mean(pm, a, b), "pm_b_to_a": mean(pm, b, a)}
    r["flips"] = (r["am_a_to_b"] > r["am_b_to_a"]) != (r["pm_a_to_b"] > r["pm_b_to_a"])
    return r


def _station_ids(gtfs: dict[str, pd.DataFrame], names) -> dict[str, int]:
    m = D.match_stations(names, gtfs["stops"])
    return {n: int(s) for n, s in zip(m.site_name, m.stop_id, strict=True) if pd.notna(s)}


def load_inputs(gtfs: dict[str, pd.DataFrame]) -> tuple[pd.DataFrame, pd.DataFrame, dict]:
    """Footfall（駅を GTFS の stop_id に）と OD（o, d, trips）と、照合の集計。"""
    if FOOTFALL_CACHE.exists():
        ff = pd.read_parquet(FOOTFALL_CACHE)
    else:
        ff = D.read_footfall(FOOTFALL)
        ff.to_parquet(FOOTFALL_CACHE, index=False)
    ids = _station_ids(gtfs, ff.site_name.unique())
    ff = ff.assign(stop_id=ff.site_name.map(ids))
    idx = D.read_station_index(FOOTFALL)
    index = dict(zip(idx.code, idx.station_name, strict=True))
    od = D.read_od(OD_FILE)
    names = {c: D.code_to_name(c, index) for c in set(od.o_code) | set(od.d_code)}
    nid = _station_ids(gtfs, set(names.values()))
    od = od.assign(o=od.o_code.map(names).map(nid), d=od.d_code.map(names).map(nid))
    stats = {
        "footfall_days": int(ff.date.nunique()), "footfall_period": f"{ff.date.min()}〜{ff.date.max()}",
        "footfall_stations": int(ff.site_name.nunique()), "footfall_stations_matched": len(ids),
        "footfall_volume_matched_%": round(float(ff[ff.stop_id.notna()]["count"].sum() / ff["count"].sum() * 100), 2),
        "od_trips_month": int(od.trips.sum()),
        "od_trips_matched_%": round(float(od[od.o.notna() & od.d.notna()].trips.sum() / od.trips.sum() * 100), 2),
        "unmatched_footfall_stations": sorted(set(ff.site_name) - set(ids)),
    }
    return ff[ff.stop_id.notna()].astype({"stop_id": int}), od[od.o.notna() & od.d.notna()], stats


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    gtfs = M.load_gtfs()
    net = M.Network.from_gtfs(gtfs, walk_links=M.WALK_LINKS, service_fixes=M.SERVICE_FIXES,
                              alternatives=M.ALTERNATIVES)
    ff, od, stats = load_inputs(gtfs)
    st = net.stations
    ent, ext = weekday_margins(ff, st)
    seed = seed_matrix(od, st)
    parts = []
    for h in HOURS:
        seg, _ = estimate_hour(net, seed, ent.loc[h], ext.loc[h])
        parts.append(seg.assign(hour=h))
    seg = pd.concat(parts, ignore_index=True)
    pt = M.per_train(seg, net.frequency)
    names = dict(zip(gtfs["stops"].stop_id, gtfs["stops"].stop_name, strict=True))
    out = P.metro_segments(pt[pt.trains > 0], names, day_type="weekday")
    P.OUT.mkdir(parents=True, exist_ok=True)
    out.to_parquet(P.OUT / "metro_segments.parquet", index=False)
    by_name = {v: k for k, v in names.items()}
    flip = direction_flip(seg, "BLUE", by_name["Rajiv Chowk"], by_name["Barakhamba"])
    prof = seg.groupby("hour").load.sum()
    RESULTS.mkdir(parents=True, exist_ok=True)
    top = P.top_segments(out, n=20)
    top.to_csv(RESULTS / "metro_top_segments_weekday.csv", index=False)
    summary = stats | {
        "weekday_entries_per_day": round(float(ent.to_numpy().sum())),
        "weekday_exits_per_day": round(float(ext.to_numpy().sum())),
        "hourly_passenger_segments": {int(h): round(float(v)) for h, v in prof.items()},
        "blue_rajiv_chowk_barakhamba": flip,
        "level_share_%": {k: round(v * 100, 1) for k, v in out.level.value_counts(normalize=True).items()},
        "rows": int(len(out)),
    }
    (RESULTS / "metro_summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=1, default=str),
                                                encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=1, default=str))
    print(top[["line", "from_stop", "to_stop", "hour", "vehicles_per_hour", "load_per_vehicle", "fullness",
               "level"]].round(2).to_string())


if __name__ == "__main__":
    main()
