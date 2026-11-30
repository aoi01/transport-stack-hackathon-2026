"""共通部品: パス、GTFS の路線パターン（停留所の並び）、距離計算、日付の区分。"""
from __future__ import annotations

import math
import os
import re
from datetime import date
from functools import lru_cache
from pathlib import Path

import duckdb
import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
GTFS = ROOT / "data/raw/gtfs_static"
GPS = ROOT / "data/interim/bus_gps"
TICKETS = ROOT / "data/raw/ticketing/October-Delhi.csv"
INTERIM = ROOT / "data/interim"
# 停留所の通過の作り方を切り替える（docs 17章）。stop_passages = tsh.passages（60m 以内で最も近い点）、
# stop_passages_v2 = tsh.passages_v2（路線に投影して補間）。モデルの材料（PASSAGES）と検証の正解（TRUTH_PASSAGES）を別に選べる
# 既定は補間版（docs 17章で比べて採用）。旧版は TSH_PASSAGES=stop_passages TSH_PROCESSED=data/processed で動く
# stop_passages_v3 = tsh.passages_term（v2 に、終点の手前で途切れた便の残りの停留所を足したもの）。
# 検証の正解の既定は v3（v2 では「見えているバスが乗る停留所まで来なかった」の約半分が終点の取りこぼしだった。
# 2026-11-22）。モデルの材料は v2 のまま（data/processed_v2 は v2 から作ってある）。
# TSH_PASSAGES を指定したときは、正解もそれに合わせる（旧版との比べ直し用）
PASSAGES = INTERIM / os.environ.get("TSH_PASSAGES", "stop_passages_v2")
TRUTH_PASSAGES = INTERIM / os.environ.get("TSH_TRUTH_PASSAGES", os.environ.get("TSH_PASSAGES", "stop_passages_v3"))
PROCESSED = ROOT / os.environ.get("TSH_PROCESSED", "data/processed_v2")
RESULTS = ROOT / os.environ.get("TSH_RESULTS", "results")
TZ = "Asia/Kolkata"

# 学習期間と検証期間（時系列で分ける：最後の1週間を検証に使う）
# 手前を走るバスの到着予測が、利用者が停留所に着く時刻よりこれだけ前（秒）までなら「乗れる」とみなす（docs 16.7）。
# 較正の週（10/18〜24）で、着く 30〜60 秒前と予測したバスは 59% で乗り遅れた（0〜30 秒前は 40%）。以前は -60
CATCH_MIN_S = -30

def _span(text: str) -> list[date]:
    parts = text.split(":")
    if len(parts) != 2:
        raise ValueError(f"期間は 'YYYY-MM-DD:YYYY-MM-DD' の形: {text!r}")
    a, b = (date.fromisoformat(p.strip()) for p in parts)
    if b < a:
        raise ValueError(f"期間の終わりが始まりより前: {text!r}")
    return [date.fromordinal(o) for o in range(a.toordinal(), b.toordinal() + 1)]


def periods() -> tuple[list[date], list[date]]:
    """学習期間と検証期間。既定は 10/1〜24 と 10/25〜31。
    小さい環境で日数を絞るときは TSH_TRAIN / TSH_TEST（例 2026-10-18:2026-10-24）で変える。"""
    train = _span(os.environ.get("TSH_TRAIN", "2026-10-01:2026-10-24"))
    test = _span(os.environ.get("TSH_TEST", "2026-10-25:2026-10-31"))
    if set(train) & set(test):
        raise ValueError("学習期間と検証期間が重なっている")
    return train, test


TRAIN_DAYS, TEST_DAYS = periods()
# 祝日（平日扱いにしない）。10/2 はガンディー生誕記念日（全国の祝日）
HOLIDAYS = {date(2026, 10, 2)}

M_PER_DEG_LAT = 110_540.0
M_PER_DEG_LNG = 111_320.0 * math.cos(math.radians(28.6))  # デリー付近


def day_type(d: date) -> str:
    """weekday / weekend（祝日は weekend 扱い）"""
    return "weekend" if d.weekday() >= 5 or d in HOLIDAYS else "weekday"


def dist_m(lat1, lng1, lat2, lng2):
    """近距離用の平面近似（デリー周辺では誤差 1% 未満）"""
    dy = (np.asarray(lat2) - np.asarray(lat1)) * M_PER_DEG_LAT
    dx = (np.asarray(lng2) - np.asarray(lng1)) * M_PER_DEG_LNG
    return np.sqrt(dx * dx + dy * dy)


_MEMORY = re.compile(r"^\d+(\.\d+)?\s*(KB|MB|GB|TB|KiB|MiB|GiB|TiB)$", re.IGNORECASE)


def duckdb_resources() -> tuple[int, str]:
    """DuckDB のスレッド数とメモリの上限。既定は 20 コアのノート PC 用（16, 20GB）。
    Colab などでは TSH_DUCKDB_THREADS / TSH_DUCKDB_MEMORY（例 2, 10GB）で絞る。"""
    raw_threads = os.environ.get("TSH_DUCKDB_THREADS", "16")
    memory = os.environ.get("TSH_DUCKDB_MEMORY", "20GB").strip()
    if not raw_threads.isdigit() or int(raw_threads) < 1:
        raise ValueError(f"TSH_DUCKDB_THREADS は 1 以上の整数: {raw_threads!r}")
    if not _MEMORY.match(memory):
        raise ValueError(f"TSH_DUCKDB_MEMORY は '10GB' のような形: {memory!r}")
    return int(raw_threads), memory


def connect() -> duckdb.DuckDBPyConnection:
    threads, memory = duckdb_resources()
    con = duckdb.connect()
    con.execute(f"SET enable_progress_bar = false; SET threads TO {threads}; SET memory_limit = '{memory}';")
    return con


@lru_cache(maxsize=1)
def stops() -> pd.DataFrame:
    s = pd.read_csv(GTFS / "stops.txt", dtype={"stop_id": str})
    return s[["stop_id", "stop_name", "stop_lat", "stop_lon"]]


@lru_cache(maxsize=1)
def routes() -> pd.DataFrame:
    return pd.read_csv(GTFS / "routes.txt", dtype={"route_id": str})


@lru_cache(maxsize=1)
def patterns() -> pd.DataFrame:
    """路線ごとの代表パターン（停留所の並び）。

    GTFS では上り・下りが別の route_id。1つの route_id に FULL/SHORT など複数の停留所列が
    あるので、FULL の便の中で最も多い停留所列を代表とする（FULL が無ければ全便から）。
    返り値: route_id, seq（0始まり）, stop_id, stop_lat, stop_lon, cum_m（始点からの累積距離）
    """
    out = PROCESSED / "patterns.parquet"
    if out.exists():
        return pd.read_parquet(out)
    con = connect()
    df = con.execute(f"""
        WITH st AS (
            SELECT trip_id, stop_id, CAST(stop_sequence AS INTEGER) AS seq
            FROM read_csv('{(GTFS / 'stop_times.txt').as_posix()}', all_varchar=true)
        ), tr AS (
            SELECT trip_id, route_id, trip_id LIKE '%\\_FULL\\_%' ESCAPE '\\' AS is_full
            FROM read_csv('{(GTFS / 'trips.txt').as_posix()}', all_varchar=true)
        ), seqs AS (
            SELECT st.trip_id, any_value(tr.route_id) AS route_id, any_value(tr.is_full) AS is_full,
                   string_agg(st.stop_id, ',' ORDER BY st.seq) AS sig
            FROM st JOIN tr USING (trip_id) GROUP BY st.trip_id
        ), ranked AS (
            SELECT route_id, sig, count(*) AS n, max(is_full::INT) AS full,
                   row_number() OVER (PARTITION BY route_id ORDER BY max(is_full::INT) DESC, count(*) DESC, sig) AS rk
            FROM seqs GROUP BY route_id, sig
        )
        SELECT route_id, sig FROM ranked WHERE rk = 1
    """).df()
    rows = []
    for r in df.itertuples():
        for i, sid in enumerate(r.sig.split(",")):
            rows.append((r.route_id, i, sid))
    p = pd.DataFrame(rows, columns=["route_id", "seq", "stop_id"]).merge(stops(), on="stop_id", how="left")
    p = p.dropna(subset=["stop_lat"]).sort_values(["route_id", "seq"]).reset_index(drop=True)
    p["seq"] = p.groupby("route_id").cumcount()
    d = dist_m(p["stop_lat"].shift(), p["stop_lon"].shift(), p["stop_lat"], p["stop_lon"])
    d = np.where(p["route_id"].eq(p["route_id"].shift()), d, 0.0)
    p["cum_m"] = pd.Series(d).groupby(p["route_id"]).cumsum().values
    p = p.merge(routes()[["route_id", "route_short_name", "route_desc", "agency_id"]], on="route_id", how="left")
    PROCESSED.mkdir(parents=True, exist_ok=True)
    p.to_parquet(out, index=False)
    return p


def gps_glob(days) -> str:
    files = [(GPS / f"date={d:%Y-%m-%d}" / "part.parquet").as_posix() for d in days]
    return "[" + ",".join(f"'{f}'" for f in files) + "]"
