"""問題4: 区間 × 日 × 時のバスの所要時間（日によるばらつきを見るため。python -m tsh.p4_link_days で作る）。

link_hour.parquet（tsh.traveltime.build）は区間 × 平日/休日 × 時の「中央値」だけなので、同じ材料
（C.PASSAGES の通過、同じ按分・同じ外れ値の除き方）から、平日の 6〜21 時について日ごとの中央値を作る。
キャッシュは data/processed_v2/p4_route_speed/link_day_hour.parquet（既存のファイルは触らない）。
カバー最大化の版（exp/p4-max-coverage）は作り直すとき data/processed_v2/p4_maxcov_oneway/ に書き、読むときはそこに
あればそれを、無ければ p4_route_speed/ のものを読む。
"""
from __future__ import annotations

import sys

import pandas as pd

from . import common as C
from . import traveltime as TT

OUT_DIR = C.PROCESSED / "p4_maxcov_oneway"            # この版が書く置き場
LINK_DAY_HOUR = OUT_DIR / "link_day_hour.parquet"
LINK_DAY_HOUR_PREV = C.PROCESSED / "p4_route_speed" / "link_day_hour.parquet"   # 読むだけ
HOURS = (6, 22)     # 6 時から 21 時台まで（路線の時間帯と同じ）


def weekdays() -> list:
    return [d for d in C.TRAIN_DAYS + C.TEST_DAYS if C.day_type(d) == "weekday"]


def build(out=LINK_DAY_HOUR) -> pd.DataFrame:
    """平日の区間 × 日 × 時の中央値の所要時間（秒）と件数。tsh.traveltime.build と同じ材料・同じ按分。"""
    days = weekdays()
    con = C.connect()
    pat = C.patterns()[["route_id", "seq", "stop_id", "cum_m"]].copy()
    pat["route_id"] = pat["route_id"].astype(int)
    con.register("pat", pat)
    con.execute("SET preserve_insertion_order = false")
    parts = [_one_day(con, d) for d in days]       # 1 日ずつ（全日を一度に窓関数にかけるとメモリが足りない）
    df = pd.concat(parts, ignore_index=True)
    out.parent.mkdir(parents=True, exist_ok=True)
    df.to_parquet(out, index=False)
    return df


def _one_day(con, day) -> pd.DataFrame:
    h0, h1 = HOURS
    return con.execute(f"""
        WITH p AS (
            SELECT ps.date, ps.vehicle_id, ps.trip_id, ps.route_id, ps.seq, ps.ts,
                   lead(ps.seq) OVER w AS seq2, lead(ps.ts) OVER w AS ts2
            FROM read_parquet({TT.passages_glob([day])}) ps
            WINDOW w AS (PARTITION BY ps.date, ps.vehicle_id, ps.trip_id ORDER BY ps.seq)
        ), pairs AS (
            SELECT p.*, epoch(ts2 - ts) AS dt_s, b.cum_m - a.cum_m AS d_m,
                   hour(timezone('{C.TZ}', ts)) AS hr
            FROM p JOIN pat a ON a.route_id = p.route_id AND a.seq = p.seq
                   JOIN pat b ON b.route_id = p.route_id AND b.seq = p.seq2
            WHERE seq2 IS NOT NULL AND seq2 - p.seq <= 5
        ), good AS (
            SELECT * FROM pairs
            WHERE d_m > 0 AND dt_s > 0 AND d_m / dt_s * 3.6 BETWEEN 1 AND 80 AND hr >= {h0} AND hr < {h1}
        ), obs AS (
            SELECT g.date, g.hr, l.stop_id AS from_stop, l2.stop_id AS to_stop,
                   g.dt_s * (l2.cum_m - l.cum_m) / g.d_m AS link_s
            FROM good g
            JOIN pat l  ON l.route_id = g.route_id AND l.seq >= g.seq AND l.seq < g.seq2
            JOIN pat l2 ON l2.route_id = g.route_id AND l2.seq = l.seq + 1
            WHERE l2.cum_m > l.cum_m
        )
        SELECT from_stop, to_stop, date, hr::TINYINT AS hr, median(link_s)::FLOAT AS sec,
               count(*)::INTEGER AS n
        FROM obs GROUP BY ALL
    """).df()


def load() -> pd.DataFrame:
    path = LINK_DAY_HOUR if LINK_DAY_HOUR.exists() else LINK_DAY_HOUR_PREV
    if not path.exists():
        raise FileNotFoundError(f"{LINK_DAY_HOUR} が無い。python -m tsh.p4_link_days で作る")
    return pd.read_parquet(path)


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    df = build()
    print(f"{len(df):,} 行, 区間 {df.groupby(['from_stop', 'to_stop']).ngroups:,}, 日 {df.date.nunique()}")


if __name__ == "__main__":
    main()
