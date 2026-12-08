"""問題5（バス側）: 路線ごとの定員。GPS で走った車両の型（9 m か 12 m か）の割合から決める。

docs/p5_root_cause_ja.md 3.4:
  - 9 m 型の電気バス（23 席・定員 36）は D- 路線だけでなく番号路線も走る（走行の 64%）。一律の定員では
    路線ごとの満員度がずれる。
  - GPS で D- 路線を 1 度でも走った車両（2026 年 10 月で 1,699 台。9 m の台数とほぼ同じ）を 9 m 型とみなし、
    路線ごとに「9 m 型の車両が走った便の割合」で 9 m と 12 m（39 席・定員 63）の定員を混ぜる。
  - 詰め込みの上限は定員の CRUSH_RATIO 倍。
  - 12 m と CNG のバスの立ち席の数は、開いた資料では確かめられていない（座席は 39 席・35 席）。

使い方: route_capacity(days) → route_id, share_9m, trips, capacity, seats, crush
"""
from __future__ import annotations

import pandas as pd

from . import common as C
from .traveltime import passages_glob

CAP_9M, SEATS_9M = 36.0, 23.0
CAP_12M, SEATS_12M = 63.0, 39.0
CRUSH_RATIO = 1.4
NINE_M_PREFIX = "D-"


def mix(share_9m: pd.Series) -> pd.DataFrame:
    """9 m の割合 → 定員・座席・上限。"""
    s = share_9m.clip(0.0, 1.0)
    cap = s * CAP_9M + (1 - s) * CAP_12M
    return pd.DataFrame({"share_9m": s, "capacity": cap, "seats": s * SEATS_9M + (1 - s) * SEATS_12M,
                         "crush": cap * CRUSH_RATIO}, index=share_9m.index)


def nine_m_vehicles(trips: pd.DataFrame, routes: pd.DataFrame) -> set[str]:
    """D- 路線を 1 度でも走った車両。trips: vehicle_id, route_id / routes: route_id, route_short_name。"""
    d = set(routes.route_id[routes.route_short_name.astype(str).str.startswith(NINE_M_PREFIX)].astype(str))
    return set(trips.vehicle_id[trips.route_id.astype(str).isin(d)])


def shares_from_trips(trips: pd.DataFrame, routes: pd.DataFrame) -> pd.DataFrame:
    """路線ごとの 9 m の割合（便の数で）。trips: 1 行 1 便（vehicle_id, route_id）。"""
    nine = nine_m_vehicles(trips, routes)
    t = trips.assign(route_id=trips.route_id.astype(str), is9=trips.vehicle_id.isin(nine))
    g = t.groupby("route_id").agg(trips=("is9", "size"), n9=("is9", "sum"))
    out = mix(g.n9 / g.trips).assign(trips=g.trips)
    return out.reset_index()


def route_capacity(days) -> pd.DataFrame:
    """GPS の停留所の通過から、期間の便（日 × 車両 × trip_id）ごとに路線の 9 m の割合と定員を出す。"""
    con = C.connect()
    trips = con.execute(f"""
        SELECT DISTINCT date, vehicle_id, trip_id, CAST(route_id AS VARCHAR) AS route_id
        FROM read_parquet({passages_glob(days)})
    """).df()
    return shares_from_trips(trips, C.routes()[["route_id", "route_short_name"]])


def default_capacity() -> pd.DataFrame:
    """GPS の無い路線の値: 12 m 型のみ（9 m は D- 路線と GPS で見えた路線にしか割り当てない）。"""
    return mix(pd.Series([0.0], index=["_default"]))
