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
# 使う期間。メトロの出力は 2024 年 9〜11 月の平日（docs/p5_root_cause_ja.md 6 章。12〜2 月は出口 > 入口の偏りが
# 大きくなる）。以前は 9〜2 月の 6 か月だった
PERIOD = (date(2024, 9, 1), date(2024, 11, 30))
# 人数の水準。DMRC の公表値（1.35〜1.40 倍）の大半は数え方の違いで、本当の移動はモデルの水準の ×1.00〜1.09
# （中心 ×1.035。docs/p5_root_cause_ja.md 2.3）。以前のような ×1.2〜1.4 の場合分けはしない
LEVEL_SCALE = {"low": 1.00, "central": 1.035, "high": 1.09}
# 出口を使わない時間帯つき事前分布の折り返しの中心（時）。到着の時間の形を、その駅の入口の時間の形を
# この時刻で折り返したものとみなす（行き帰りの対称。docs/p5_root_cause_ja.md 2.1）
MIRROR_CENTER = 14.25
# 日ごとの幅の分位
DAY_QUANTILES = (0.10, 0.90)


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


def in_period(footfall: pd.DataFrame, period: tuple[date, date] | None = PERIOD) -> pd.DataFrame:
    if period is None:
        return footfall
    d = pd.to_datetime(footfall.date).dt.date
    return footfall[(d >= period[0]) & (d <= period[1])]


def weekday_dates(footfall: pd.DataFrame, holidays: set[date] = HOLIDAYS) -> list[date]:
    d = pd.to_datetime(pd.Series(footfall.date.unique()))
    return sorted(x.date() for x in d if x.day_of_week < 5 and x.date() not in holidays)


def mirror_shape(entries: pd.DataFrame, center: float = MIRROR_CENTER) -> pd.DataFrame:
    """駅ごとの到着の時間の形（出口を使わない）。入口の時間の形（index = 0〜23 時、各駅で和 1）を center 時で
    折り返す。h 時台の中央 h + 0.5 を 2·center − (h + 0.5) に移し、時台の中央の値を線形に補う。
    返り値: index = 0〜23 時、columns = 駅、各駅で和 1（入口の無い駅は一様）。"""
    e = entries.reindex(index=range(24), fill_value=0.0)
    tot = e.sum(axis=0)
    shape = e.div(tot.where(tot > 0, 1.0), axis=1)
    mids = np.arange(24) + 0.5
    target = 2 * center - mids
    out = np.empty_like(shape.to_numpy())
    for k, col in enumerate(shape.columns):
        out[:, k] = np.interp(target, mids, shape[col].to_numpy(), left=0.0, right=0.0)
    s = out.sum(axis=0)
    out = np.where(s[None, :] > 0, out / np.where(s > 0, s, 1.0)[None, :], 1.0 / 24)
    return pd.DataFrame(out, index=range(24), columns=shape.columns)


def hour_seed(seed: np.ndarray, arrival: pd.DataFrame | None, hour: int, stations: list[int]) -> np.ndarray:
    """h 時台の種。arrival（mirror_shape）があれば到着駅の列にその時台の形を掛ける。None なら時間帯なし。"""
    if arrival is None:
        return seed
    b = arrival.reindex(columns=stations, fill_value=1.0 / 24).loc[hour].to_numpy()
    return seed * b[None, :]


def prior_exit_error(seed: np.ndarray, entries: pd.DataFrame, exits: pd.DataFrame, stations: list[int],
                     arrival: pd.DataFrame | None, hours: list[int] = HOURS) -> dict:
    """出口を使わずに、入口と種だけで駅 × 時台の出口を当てたときの誤差（OD の時間帯の欠けの大きさ）。
    予測の出口 = Σ_o 入口_o(h) × 種_h[o, d] / Σ_d 種_h[o, d]。誤差 = Σ|予測 − 実際| / Σ実際（%）。
    駅ごとの誤差の中央値（1 日の出口 1,000 人以上の駅）もあわせて返す。"""
    errs, acts = [], []
    for h in hours:
        s = hour_seed(seed, arrival, h, stations)
        rs = s.sum(axis=1, keepdims=True)
        share = np.divide(s, rs, out=np.zeros_like(s), where=rs > 0)
        pred = entries.loc[h].reindex(stations, fill_value=0.0).to_numpy() @ share
        act = exits.loc[h].reindex(stations, fill_value=0.0).to_numpy()
        # 入口の合計に合わせる（出口 > 入口の記録の偏りを誤差に入れない）
        act = act * (pred.sum() / act.sum()) if act.sum() > 0 else act
        errs.append(np.abs(pred - act))
        acts.append(act)
    e, a = np.array(errs), np.array(acts)
    by_station = e.sum(axis=0) / np.where(a.sum(axis=0) > 0, a.sum(axis=0), np.nan)
    big = a.sum(axis=0) >= 1000
    return {"station_hour_err_%": round(float(e.sum() / a.sum() * 100), 2),
            "station_median_err_%": round(float(np.nanmedian(by_station[big]) * 100), 2),
            "stations": int(big.sum())}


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


def daily_margins(footfall: pd.DataFrame, stations: list[int], day: date) -> tuple[pd.DataFrame, pd.DataFrame]:
    """1 日分の駅 × 時の入場・出場（index = 0〜23 時、columns = stations）。"""
    x = footfall[pd.to_datetime(footfall.date).dt.date == day]
    out = []
    for kind in ("entry", "exit"):
        y = x[x.kind == kind].groupby(["hour", "stop_id"])["count"].sum().unstack(fill_value=0.0)
        out.append(y.reindex(index=range(24), columns=stations, fill_value=0.0))
    return out[0], out[1]


def hourly_loads(net: M.Network, seed: np.ndarray, ent: pd.DataFrame, ext: pd.DataFrame,
                 arrival: pd.DataFrame | None) -> pd.DataFrame:
    """時台ごとに種を入場・出場に合わせて区間に乗せる。返り値: line, from_stop, to_stop, hour, load。"""
    parts = []
    for h in HOURS:
        seg, _ = estimate_hour(net, hour_seed(seed, arrival, h, net.stations), ent.loc[h], ext.loc[h])
        parts.append(seg.assign(hour=h))
    return pd.concat(parts, ignore_index=True)


KEY = ["line", "from_stop", "to_stop", "hour"]


def scenario_range(loads: dict[int, pd.DataFrame], freqs: dict[str, pd.DataFrame]) -> pd.DataFrame:
    """仮定の幅: 水準（LEVEL_SCALE の low / high）× 乗り換えの手間（loads のキー）× 本数（freqs）の組み合わせの
    1 列車あたりの人数の最小と最大。返り値: KEY, load_low, load_high。"""
    res = None
    for seg in loads.values():
        for fr in freqs.values():
            pt = M.per_train(seg, fr)
            for k in ("low", "high"):
                v = pt[KEY].assign(v=(pt.load / pt.trains.where(pt.trains > 0)) * LEVEL_SCALE[k])
                if res is None:
                    res = v.rename(columns={"v": "load_low"}).assign(load_high=v.v)
                else:
                    m = res.merge(v, on=KEY, how="left")
                    res = res.assign(load_low=np.fmin(res.load_low, m.v.to_numpy()),
                                     load_high=np.fmax(res.load_high, m.v.to_numpy()))
    return res


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    gtfs = M.load_gtfs()
    nets = {t: M.Network.from_gtfs(gtfs, walk_links=M.WALK_LINKS, service_fixes=M.SERVICE_FIXES,
                                   alternatives=M.ALTERNATIVES, transfer_penalty_s=t)
            for t in M.TRANSFER_PENALTY_RANGE_S}
    net = nets[M.TRANSFER_PENALTY_S]
    ff_all, od, stats = load_inputs(gtfs)
    ff = in_period(ff_all)
    st = net.stations
    ent, ext = weekday_margins(ff, st)
    seed = seed_matrix(od, st)
    arrival = mirror_shape(ent)
    prior = {"no_time_of_day": prior_exit_error(seed, ent, ext, st, None),
             f"mirror_{MIRROR_CENTER}": prior_exit_error(seed, ent, ext, st, arrival),
             "mirror_13.86": prior_exit_error(seed, ent, ext, st, mirror_shape(ent, 13.86))}
    # 中心: 期間の平日の平均、乗り換え 300 秒、時刻表の本数、水準 ×1.035
    loads = {t: hourly_loads(n, seed, ent, ext, arrival) for t, n in nets.items()}
    seg = loads[M.TRANSFER_PENALTY_S]
    freqs = {"timetable": net.frequency,
             "green_branch_low": M.scale_frequency(net.frequency, gtfs["stops"], "GREEN", M.GREEN_BRANCH,
                                                   M.GREEN_BRANCH_FREQ_LOW)}
    central = seg.assign(load=seg.load * LEVEL_SCALE["central"])
    pt = M.per_train(central, net.frequency)
    # 日ごとの幅: 期間の平日 1 日ずつ同じ手順で推定し、1 列車あたりの人数の分位
    days = weekday_dates(ff)
    per_day = []
    for d in days:
        e_d, x_d = daily_margins(ff, st, d)
        s_d = hourly_loads(net, seed, e_d, x_d, mirror_shape(e_d))
        per_day.append(s_d.load.to_numpy())
    q = np.quantile(np.vstack(per_day), DAY_QUANTILES, axis=0) * LEVEL_SCALE["central"]
    day = seg[KEY].assign(day_low=q[0], day_high=q[1])
    day = day.merge(net.frequency, on=["line", "from_stop", "to_stop", "hour"], how="left")
    day = day.assign(load_day_low=day.day_low / day.trains.where(day.trains > 0),
                     load_day_high=day.day_high / day.trains.where(day.trains > 0))[KEY + ["load_day_low",
                                                                                         "load_day_high"]]
    rng = scenario_range(loads, freqs)
    pt = pt.merge(day, on=KEY, how="left").merge(rng, on=KEY, how="left")
    # 中心と同じく、幅も詰め込みの上限（満員）で頭打ちにする
    crush = pt.capacity * M.METRO_CRUSH_SHARE
    for c in ("load_day_low", "load_day_high", "load_low", "load_high"):
        pt[c] = np.fmin(pt[c], crush)
    names = dict(zip(gtfs["stops"].stop_id, gtfs["stops"].stop_name, strict=True))
    period = f"{PERIOD[0]}〜{PERIOD[1]}の平日" if PERIOD else "全期間の平日"
    keep = pt[pt.trains > 0]
    out = P.metro_segments(keep, names, day_type="weekday", period=period)
    P.OUT.mkdir(parents=True, exist_ok=True)
    out.to_parquet(P.OUT / "metro_segments.parquet", index=False)
    by_name = {v: k for k, v in names.items()}
    flip = direction_flip(central, "BLUE", by_name["Rajiv Chowk"], by_name["Barakhamba"])
    prof = central.groupby("hour").load.sum()
    RESULTS.mkdir(parents=True, exist_ok=True)
    top = P.top_segments(out, n=20)
    top.to_csv(RESULTS / "metro_top_segments_weekday.csv", index=False)
    summary = stats | {
        "period": period, "weekdays_used": len(days),
        "level_scale": LEVEL_SCALE, "transfer_penalty_range_s": list(M.TRANSFER_PENALTY_RANGE_S),
        "green_branch_freq_low": M.GREEN_BRANCH_FREQ_LOW,
        "capacity": {k: M.CAPACITY[k] for k in sorted(M.CAPACITY)},
        "prior_exit_error": prior,
        "weekday_entries_per_day": round(float(ent.to_numpy().sum())),
        "weekday_exits_per_day": round(float(ext.to_numpy().sum())),
        "hourly_passenger_segments": {int(h): round(float(v)) for h, v in prof.items()},
        "blue_rajiv_chowk_barakhamba": flip,
        "over_capacity_cells": over_capacity(out),
        "level_share_%": {k: round(v * 100, 1) for k, v in out.level.value_counts(normalize=True).items()},
        "rows": int(len(out)),
    }
    (RESULTS / "metro_summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=1, default=str),
                                                encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=1, default=str))
    print(top[["line", "from_stop", "to_stop", "hour", "vehicles_per_hour", "load_per_vehicle", "load_day_low",
               "load_day_high", "load_low", "load_high", "fullness", "level"]].round(2).to_string())


def over_capacity(out: pd.DataFrame) -> dict:
    """定員を超えるマスの数を 3 層で: 中心、日ごとの幅の上の端、仮定の幅の上の端。満員（8 人/m²）の割合の最大も。"""
    cap = out.capacity
    crush = cap * M.METRO_CRUSH_SHARE
    return {
        "central": int((out.load_per_vehicle > cap).sum()),
        "day_high": int((out.load_day_high > cap).sum()),
        "assumption_low": int((out.load_low > cap).sum()),
        "assumption_high": int((out.load_high > cap).sum()),
        "max_fullness_central": round(float(out.fullness.max()), 3),
        "max_share_of_crush_assumption_high": round(float((out.load_high / crush).max()), 3),
    }


if __name__ == "__main__":
    main()
