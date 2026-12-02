"""問題2: 電子乗車券から、路線 × 区間 × 時間帯ごとの車内人数と混雑度を推定する。

手順:
  1. 乗車券の route（例 8UP）を GTFS の route_short_name で route_id に対応づける（上り/下りは別 route_id）。
  2. 乗車・降車の停留所名を、その路線の代表パターンの停留所と照合する（tsh.stopmatch: 完全一致 → 略語・音写の
     規則 → ガードつきのあいまい一致 → 地理的な退避、さらに車両番号つきの券の GPS で名前の別名を学ぶ）。
     乗車 seq i、降車 seq j（i より後で最初に出てくる同名停留所）。j <= i の券は捨てる。
  3. 券 1 枚の乗客（passenger_count 人）は、乗車時刻の時間帯に区間 i→i+1, …, j-1→j に乗っていたとみなす。
  4. 路線 × 区間 × 日 × 時間帯の「乗っていた人数（標本）」を、その日・時間帯にその路線を走った便の数で割り、
     1便あたりの標本人数にする。便の数は GPS で実際に走った便（GPS が無い路線は GTFS の時刻表）。
  5. 電子乗車券は全バス乗車券の 3〜4% しか捕捉していない（ハッカソンのブリーフ）。中央値 3.5% として
     拡大係数 1/0.035 ≈ 28.6 を掛け、全乗客ベースの車内人数にする（3% と 4% の場合も幅として出す）。
  6. 定員の仮定（標準 12m 車、座席 35、快適な立席を含め 60）で 3 段階に分ける:
       座れる（≤35人）/ 立つ（35〜60人）/ 混雑（>60人）
  7. 信頼度は、そのマスの推定に使った券の枚数 n で決める（ポアソン近似で相対誤差 ≈ 1/√n）:
       高: n ≥ 30（±30% 以内）/ 中: 10 ≤ n < 30 / 低: n < 10
"""
from __future__ import annotations

import json
import os
import sys

import numpy as np
import pandas as pd

from . import common as C
from . import stopmatch as SM
from .stopmatch import norm  # noqa: F401  （以前からの名前で使えるように）
from .traveltime import passages_glob

CAPTURE_SHARE = 0.035                  # 電子乗車券の捕捉率（3〜4% の中央）
EXPANSION = 1 / CAPTURE_SHARE          # ≈ 28.6
SEATS = 35
COMFORT = 60
CRUSH = 100   # 12m 車の詰め込み時の上限の目安
LEVELS = ["座れる", "立つ", "混雑"]


def level(load: float) -> str:
    if load <= SEATS:
        return LEVELS[0]
    if load <= COMFORT:
        return LEVELS[1]
    return LEVELS[2]


def confidence(n: float) -> str:
    return "高" if n >= 30 else ("中" if n >= 10 else "低")


def load_tickets() -> pd.DataFrame:
    """乗車券の CSV を読み、路線（route_id）と日付を付ける（停留所の照合の前）。"""
    con = C.connect()
    tk = con.execute(f"""
        SELECT CAST(passenger_count AS INT) AS pax, TRY_CAST(amount AS DOUBLE) AS amount,
               NULLIF(NULLIF(vehicle_number, 'NULL'), '') AS vehicle_number,
               route, start_stop_name, end_stop_name, is_ac,
               CAST(created_at AS TIMESTAMPTZ) AS created_at
        FROM read_csv('{C.TICKETS.as_posix()}', all_varchar=true)
    """).df()
    tk["created_at"] = tk.created_at.dt.tz_convert(C.TZ)
    r = C.routes()[["route_id", "route_short_name"]].rename(columns={"route_short_name": "route"})
    tk = tk.merge(r, on="route", how="left")
    tk["date"] = tk.created_at.dt.date
    return tk


def build_tickets(rebuild: bool = False) -> pd.DataFrame:
    """乗車券を読み、路線・乗車 seq・降車 seq を付けた表を返す（data/processed/tickets_matched.parquet）。

    照合の中身は tsh.stopmatch。（路線, 名前）ごとの結果は data/processed/stop_match.parquet、
    名前を含まない集計は results/stop_match_metrics.json に保存する。
    """
    out = C.PROCESSED / "tickets_matched.parquet"
    if out.exists() and not rebuild:
        return pd.read_parquet(out)
    tk = load_tickets()
    pat = C.patterns()
    pairs = SM.name_pairs(tk)
    mt = SM.match_names(pairs, pat)
    gv, pk = SM.gps_votes(tk[tk.route_id.notna()], mt, pat, C.TRAIN_DAYS)   # 検証週は使わない
    fin = SM.resolve(mt, gv, pat)
    tk = SM.assign(tk, fin)
    tk["hr"] = tk.created_at.dt.hour
    tk["day_type"] = tk.date.map(C.day_type)
    g = gv.rename(columns={"n": "gps_n", "share": "gps_share", "margin": "gps_margin"})
    tab = fin.merge(mt[["route_id", "name", "seqs", "how", "step"]].rename(
        columns={"seqs": "seqs_str", "how": "how_str", "step": "step_str"}), on=["route_id", "name"])
    tab.merge(g, on=["route_id", "name"], how="left").merge(pairs, on=["route_id", "name"], how="left") \
       .to_parquet(C.PROCESSED / "stop_match.parquet", index=False)
    m = SM.metrics(tk, mt, fin, gv, pk)
    m["gps_votes_learned_from"] = f"{C.TRAIN_DAYS[0]}..{C.TRAIN_DAYS[-1]}"
    (C.RESULTS).mkdir(exist_ok=True)
    (C.RESULTS / "stop_match_metrics.json").write_text(json.dumps(m, ensure_ascii=False, indent=1), encoding="utf-8")
    print("乗車券の対応づけ:", {k: m[k] for k in ("tickets", "route_matched_%", "unmatched_ends_%",
                                              "tickets_both_ends_matched_forward_%", "tickets_by_method_%")})
    tk.to_parquet(out, index=False)
    return tk


def trips_per_hour(days) -> pd.DataFrame:
    """路線 × 日 × 時間帯に GPS で実際に走った便の数（GPS の無い路線は GTFS 時刻表の便数）。"""
    con = C.connect()
    g = con.execute(f"""
        SELECT CAST(route_id AS VARCHAR) AS route_id, date,
               hour(timezone('{C.TZ}', t0)) AS hr, count(*) AS trips
        FROM (SELECT date, route_id, vehicle_id, trip_id, min(ts) AS t0
              FROM read_parquet({passages_glob(days)})
              GROUP BY ALL)
        GROUP BY ALL
    """).df()
    sched = pd.read_parquet(C.PROCESSED / "schedule.parquet")
    first = sched.groupby(["route_id", "trip_id"]).t_s.min().reset_index()
    first["hr"] = (first.t_s // 3600) % 24
    sh = first.groupby(["route_id", "hr"]).size().rename("sched_trips").reset_index()
    return g, sh


def trips_per_segment_hour(days) -> pd.DataFrame:
    """路線 × 区間（seq）× 日 × 時間帯に、その停留所を通った便の数（GPS の補間版の通過から）。

    始発の時刻で数える trips_per_hour では、長い路線で 7 時台に出た便が 8 時台にこの区間を通っても 8 時台に
    入らない。券は乗った時刻で数えるので、分子と分母の時刻がずれて、一部の時間帯の車内人数が何倍にもなる
    （experiments/p5_bus_scaling、2026-12-01）。"""
    con = C.connect()
    return con.execute(f"""
        SELECT CAST(route_id AS VARCHAR) AS route_id, seq, date,
               hour(timezone('{C.TZ}', ts)) AS hr, count(DISTINCT (vehicle_id, trip_id)) AS seg_trips
        FROM read_parquet({passages_glob(days)})
        GROUP BY ALL
    """).df()


def normalize_segment_trips(seg: pd.DataFrame, route_hour: pd.DataFrame) -> pd.DataFrame:
    """区間を通った便の数を、時間帯の配分だけに使う。区間ごと（路線 × seq × 平日/休日）の 1 日の合計を、
    始発の時刻で数えた路線の便数の合計に合わせる。

    区間の通過だけで数えると、通過の取りこぼし・途中の折り返し・便番号の付け替えで、始発で数えた便の
    0.75 倍（中央値）しか数えられず、車内人数が膨らむ（2026-12-01、検証週で 100 人超のマスが 5.5% → 11.2%）。
    seg: route_id, seq, day_type, hr, seg_trips / route_hour: route_id, day_type, hr, trips"""
    total = route_hour.groupby(["route_id", "day_type"]).trips.sum().rename("route_total")
    s = seg.merge(total.reset_index(), on=["route_id", "day_type"], how="left")
    seq_total = s.groupby(["route_id", "seq", "day_type"]).seg_trips.transform("sum")
    s["seg_trips"] = np.where(s.route_total.notna() & (seq_total > 0),
                              s.seg_trips / seq_total * s.route_total, np.nan)
    return s[["route_id", "seq", "day_type", "hr", "seg_trips"]]


# 販売経路の障害（docs/p5_root_cause_ja.md 1 章）: 10/17 12 時〜10/19 10 時（IST）に車両番号なしの販売経路が
# 止まり、QR の経路（車両番号つき）は平常以上だった。この間の券は、他の日の同じ平日/休日 × 時台の
# 「全部の券 ÷ 車両番号つきの券」の比で、車両番号つきの券を引き伸ばして補う
OUTAGE = (pd.Timestamp("2026-10-17 12:00", tz=C.TZ), pd.Timestamp("2026-10-19 10:00", tz=C.TZ))
# 車両番号つきの券を、自分のバスがその乗車停留所を通った時刻の時台で数える（購入はバスの通過の中央値 44 秒後。
# 区間の時刻で数えると時台の境目で取り違える）。通過がこれより前の券は購入の時刻のまま
TICKET_GPS_MAX_LAG_S = 1800


def _flag(name: str, default: str, allowed: tuple[str, ...]) -> str:
    v = os.environ.get(name, default)
    if v not in allowed:
        raise ValueError(f"{name} は {allowed} のどれか: {v!r}")
    return v


def outage_repair_on() -> bool:
    """TSH_OUTAGE_REPAIR=0 で販売経路の障害の補修を止める（直す前との比べ用）。"""
    return _flag("TSH_OUTAGE_REPAIR", "1", ("0", "1")) == "1"


def ticket_hour_mode() -> str:
    """券の時台の決め方。gps = 車両番号つきの券は GPS の通過時刻、purchase = 購入の時刻（以前）。"""
    return _flag("TSH_TICKET_HOUR", "gps", ("gps", "purchase"))


def denominator_mode() -> str:
    """分母の数え方。gps = GPS のある路線は GPS の便で一貫して数える、mixed = GPS の捕捉が半分未満の路線は
    時刻表（以前）。docs/p5_root_cause_ja.md 3.3"""
    return _flag("TSH_DENOM", "gps", ("gps", "mixed"))


def repair_outage(tk: pd.DataFrame, window: tuple[pd.Timestamp, pd.Timestamp] = OUTAGE) -> pd.DataFrame:
    """障害の間の券の pax を補う。tk: created_at, vehicle_number, pax, day_type, hr, date。
    比 r = 他の日の（全部の pax ÷ 車両番号つきの pax）を平日/休日 × 時台で。障害の日 × 時台ごとに、
    車両番号つきの券の pax に (r·V − N) / V を掛ける（V, N はその日 × 時台の車両番号つき・なしの pax）。"""
    inside = (tk.created_at >= window[0]) & (tk.created_at < window[1])
    if not inside.any():
        return tk.assign(pax=tk.pax.astype(float))
    has_v = tk.vehicle_number.notna()
    out = tk[~inside]
    tot = out.groupby(["day_type", "hr"]).pax.sum()
    veh = out[has_v[~inside]].groupby(["day_type", "hr"]).pax.sum()
    ratio = (tot / veh).rename("r")
    w = tk[inside].assign(v=has_v[inside]).groupby(["date", "day_type", "hr", "v"]).pax.sum().unstack(fill_value=0)
    w = w.reindex(columns=[False, True], fill_value=0).rename(columns={False: "N", True: "V"}).reset_index()
    w = w.merge(ratio.reset_index(), on=["day_type", "hr"], how="left")
    # 障害の間も少しは車両番号なしの券があるので、その分を差し引いて合計を r·V に寄せる
    w["w"] = np.where(w.V > 0, np.maximum(1.0, (w.r.fillna(1.0) * w.V - w.N) / w.V.where(w.V > 0, 1)), 1.0)
    t = tk.assign(pax=tk.pax.astype(float))
    key = t[inside & has_v][["date", "day_type", "hr"]].merge(w[["date", "day_type", "hr", "w"]], how="left",
                                                               on=["date", "day_type", "hr"])
    t.loc[inside & has_v, "pax"] = t.loc[inside & has_v, "pax"].to_numpy() * key.w.fillna(1.0).to_numpy()
    return t


def gps_ticket_hour(tk: pd.DataFrame, days) -> pd.DataFrame:
    """車両番号つきの券の時台を、そのバスが乗車停留所（seq i）を通った時刻の時台にする（ASOF: 購入より前で
    最も近い通過、TICKET_GPS_MAX_LAG_S 以内）。列 hr_src（gps / purchase）を足す。"""
    t = tk.reset_index(drop=True).assign(_row=lambda d: np.arange(len(d)))
    v = t[t.vehicle_number.notna() & (t.j > t.i)]
    if v.empty:
        return t.drop(columns="_row").assign(hr_src="purchase")
    con = C.connect()
    con.register("v", v[["_row", "vehicle_number", "route_id", "i", "created_at"]].assign(
        route_id=v.route_id.astype(str), i=v.i.astype(int), ts_buy=v.created_at.dt.tz_convert("UTC")))
    r = con.execute(f"""
        SELECT v._row, hour(timezone('{C.TZ}', p.ts)) AS hr_gps, epoch(v.ts_buy - p.ts) AS lag_s
        FROM v ASOF JOIN (SELECT vehicle_id, CAST(route_id AS VARCHAR) AS route_id, seq, ts
                          FROM read_parquet({passages_glob(days)})) p
          ON v.vehicle_number = p.vehicle_id AND v.route_id = p.route_id AND v.i = p.seq AND v.ts_buy >= p.ts
    """).df()
    r = r[r.lag_s <= TICKET_GPS_MAX_LAG_S]
    t["hr_src"] = "purchase"
    t["hr"] = t.hr.astype("int64")
    t.loc[r._row.to_numpy(), "hr"] = r.hr_gps.to_numpy(dtype="int64")
    t.loc[r._row.to_numpy(), "hr_src"] = "gps"
    return t.drop(columns="_row")


TRIPS_MODES = ("start", "segment")


def trips_mode() -> str:
    """便数の数え方。start = 便の始発の時刻（Phase 1）、segment = 区間を通った時刻。TSH_TRIPS_BY で選ぶ。"""
    mode = os.environ.get("TSH_TRIPS_BY", "start")
    if mode not in TRIPS_MODES:
        raise ValueError(f"TSH_TRIPS_BY は {TRIPS_MODES} のどれか: {mode!r}")
    return mode


def choose_trips(agg: pd.DataFrame, mode: str) -> tuple[np.ndarray, np.ndarray]:
    """マスごとの分母（期間の便数の合計）と、その出どころ。
    agg: trips（始発の時刻で数えた GPS の便）, seg_trips（区間を通った便）, sched_trips, ndays, use_sched"""
    base = np.where(agg.use_sched, agg.sched_trips * agg.ndays, agg.trips)
    src = np.where(agg.use_sched, "時刻表", "GPS")
    if mode == "segment":
        seg = agg.seg_trips.to_numpy(dtype=float)
        use_seg = (~agg.use_sched.to_numpy(dtype=bool)) & (np.nan_to_num(seg) > 0)
        base = np.where(use_seg, seg, base)
        src = np.where(use_seg, "GPS区間", src)
    return np.asarray(base, dtype=float), src


def build(days=C.TRAIN_DAYS, tag: str = "train") -> pd.DataFrame:
    """路線 × 区間 × 平日/休日 × 時間帯 の混雑推定表を作る。"""
    tk = build_tickets()
    if outage_repair_on():
        tk = repair_outage(tk)
    tk = tk[(tk.j > tk.i) & tk.date.isin(set(days))]
    if ticket_hour_mode() == "gps":
        tk = gps_ticket_hour(tk, days)
    con = C.connect()
    con.register("tk", tk[["route_id", "date", "day_type", "hr", "i", "j", "pax"]])
    seg = con.execute("""
        WITH s AS (SELECT * FROM tk, range(0, 400) r(k) WHERE k >= i AND k < j)
        SELECT route_id, k AS seq, date, day_type, hr, sum(pax) AS pax, count(*) AS n_tickets
        FROM s GROUP BY ALL
    """).df()
    trips, sched_trips = trips_per_hour(days)
    trips["date"] = pd.to_datetime(trips.date).dt.date
    # 日 × 時間帯の便数（GPS）。その路線に GPS が無い場合は時刻表の便数で代用
    day_info = pd.DataFrame({"date": days, "day_type": [C.day_type(d) for d in days]})
    ndays = day_info.groupby("day_type").size()
    gps_routes = set(trips.route_id)
    tr_dt = trips.merge(day_info, on="date").groupby(["route_id", "day_type", "hr"]).trips.sum().reset_index()
    agg = seg.groupby(["route_id", "seq", "day_type", "hr"]).agg(
        pax=("pax", "sum"), n_tickets=("n_tickets", "sum"), days_with_tickets=("date", "nunique")).reset_index()
    agg = agg.merge(tr_dt, on=["route_id", "day_type", "hr"], how="left")
    agg = agg.merge(sched_trips, on=["route_id", "hr"], how="left")
    agg["ndays"] = agg.day_type.map(ndays)
    # 路線ごとの GPS の捕捉率 = GPS で見えた便数 / 時刻表の便数。半分未満なら GPS の便数は少なすぎるので時刻表を使う
    gps_total = trips.groupby("route_id").trips.sum()
    sched_day = sched_trips.groupby("route_id").sched_trips.sum() * len(days)
    coverage = (gps_total / sched_day).reindex(sched_day.index).fillna(0)
    low_cov = set(coverage[coverage < 0.5].index) | (set(agg.route_id) - gps_routes)
    if denominator_mode() == "gps":
        # GPS で見えた路線は GPS の便だけで数える（見えない時台は券の出た日数で下から支える）。時刻表は GPS の無い路線だけ
        agg["use_sched"] = ~agg.route_id.isin(gps_routes)
        agg["trips"] = agg.trips.where(~agg.use_sched)
    else:
        agg["use_sched"] = agg.route_id.isin(low_cov) | agg.trips.isna()
    mode = trips_mode()
    if mode == "segment":
        st = trips_per_segment_hour(days)
        st["date"] = pd.to_datetime(st.date).dt.date
        st = st.merge(day_info, on="date").groupby(["route_id", "seq", "day_type", "hr"]).seg_trips.sum()
        st = normalize_segment_trips(st.reset_index(), tr_dt)
        agg = agg.merge(st, on=["route_id", "seq", "day_type", "hr"], how="left")
    else:
        agg["seg_trips"] = np.nan
    total, src = choose_trips(agg, mode)
    agg["trips_total"] = total
    # 券が出た日には少なくとも1便は走っている
    agg["trips_total"] = np.fmax(agg.trips_total.fillna(0), agg.days_with_tickets)
    agg["trips_src"] = src
    agg = agg[agg.trips_total > 0].copy()
    agg["sample_per_trip"] = agg.pax / agg.trips_total
    agg["load_raw"] = agg.sample_per_trip * EXPANSION
    # 物理的な上限で頭打ちにする。上限にかかるマスは、その路線の電子乗車券の比率が平均（3.5%）より高いとみられる
    agg["capped"] = agg.load_raw > CRUSH
    agg["load"] = agg.load_raw.clip(upper=CRUSH)
    agg["load_lo"] = (agg.sample_per_trip / 0.04).clip(upper=CRUSH)   # 捕捉率 4% のとき
    agg["load_hi"] = (agg.sample_per_trip / 0.03).clip(upper=CRUSH)   # 捕捉率 3% のとき
    rel = 1.645 / np.sqrt(agg.n_tickets.clip(lower=1))   # 標本の少なさによる 90% 区間（ポアソン近似）
    agg["load_ci_lo"] = agg.load * np.clip(1 - rel, 0, None)
    agg["load_ci_hi"] = (agg.load * (1 + rel)).clip(upper=CRUSH)
    agg["level"] = agg.load.map(level)
    agg["confidence"] = agg.n_tickets.map(confidence)
    pat = C.patterns()[["route_id", "seq", "stop_id", "stop_name"]]
    agg = agg.merge(pat, on=["route_id", "seq"], how="left")
    out = C.PROCESSED / tag
    out.mkdir(parents=True, exist_ok=True)
    agg.to_parquet(out / "crowding.parquet", index=False)
    seg.to_parquet(out / "crowding_daily.parquet", index=False)
    trips.to_parquet(out / "trips_per_day_hour.parquet", index=False)
    print(f"[{tag}] 混雑推定 {len(agg):,} マス（路線 {agg.route_id.nunique():,}）→ {out}")
    return agg


class CrowdingModel:
    def __init__(self, tag: str = "train"):
        a = pd.read_parquet(C.PROCESSED / tag / "crowding.parquet")
        self.cell = {(r.route_id, r.seq, r.day_type, r.hr): (r.load, r.n_tickets, r.load_ci_lo, r.load_ci_hi)
                     for r in a.itertuples()}

    def leg(self, route_id: str, i: int, j: int, day_type: str, hr: int) -> dict:
        """乗車区間 i→j で最も混む区間の推定（乗客が体験する最悪の混雑）。"""
        best = None
        for k in range(i, j):
            v = self.cell.get((route_id, k, day_type, hr))
            if v is None:
                continue
            if best is None or v[0] > best[0]:
                best = v
        if best is None:
            return {"level": "不明", "load": None, "confidence": "データなし"}
        load, n, lo, hi = best
        return {"level": level(load), "load": round(float(load)), "load_90ci": [round(float(lo)), round(float(hi))],
                "confidence": confidence(n), "tickets_used": int(n)}


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    which = sys.argv[1] if len(sys.argv) > 1 else "train"
    if which == "tickets":   # 停留所名の照合をやり直す（GPS の多数決は data/processed/stop_alias_gps.parquet を使い回す）
        build_tickets(rebuild=True)
    elif which == "all":
        build(C.TRAIN_DAYS + C.TEST_DAYS, "all")
    elif which == "test":
        build(C.TEST_DAYS, "test")
    else:
        build(C.TRAIN_DAYS, "train")


if __name__ == "__main__":
    main()
