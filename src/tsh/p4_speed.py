"""問題4: 渋滞を考えた所要時間（要項 2.1「traffic を考えて所要時間と本数を見積もる」）。

材料は Phase 1 の区間ごと・時間帯ごとのバスの所要時間（data/processed_v2/all/link_hour.parquet: バス停の間の
区間 × 平日/休日 × 時、中央値の秒と区間の長さ）。2026 年 10 月の 1 か月の GPS から作ったもの。
停車の時間も入った「実際のバスの速度」なので、同じように止まりながら走るフィーダーにそのまま使える。

駅ごとの速度 v_s(h) = 駅から radius_m 以内の区間の、距離で重みをつけた平均の速度
                   = Σ 長さ / Σ 所要時間（時 h、平日）。区間が少ない駅は市全体の値で代用する。
所要時間（片道）= 路線長 / v_s(h) + 折り返しの待ち（layover）。
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from . import common as C

LINK_HOUR = C.PROCESSED / "all" / "link_hour.parquet"
RADIUS_M = 3500
MIN_LINKS = 20
MAX_ROUTE_KM = 7.0
LAYOVER_MIN = 5.0


def local_speed(links: pd.DataFrame, lat: float, lon: float, radius_m: float = RADIUS_M,
                min_links: int = MIN_LINKS, fallback: pd.Series | None = None) -> pd.Series:
    """時 → 速度（km/h）。links: hr, lat, lon（区間の中点）, link_m, sec。"""
    d = np.hypot((links.lat - lat) * C.M_PER_DEG_LAT, (links.lon - lon) * C.M_PER_DEG_LNG)
    x = links[d <= radius_m]
    counts = x.groupby("hr").size()
    g = x.groupby("hr")
    sp = (g.link_m.sum() / g.sec.sum() * 3.6)
    if fallback is not None:
        few = counts.reindex(fallback.index, fill_value=0) < min_links
        sp = sp.reindex(fallback.index)
        sp[few] = fallback[few]
    return sp


def city_speed(links: pd.DataFrame) -> pd.Series:
    g = links.groupby("hr")
    return g.link_m.sum() / g.sec.sum() * 3.6


def trip_minutes(length_km: float, speed_kmh: pd.Series, layover_min: float = LAYOVER_MIN) -> pd.Series:
    """片道の所要時間（分）と折り返しの待ち。7 km を超える路線は要項の制約違反なので ValueError。"""
    if length_km > MAX_ROUTE_KM + 1e-9:
        raise ValueError(f"路線は {MAX_ROUTE_KM} km まで: {length_km}")
    return length_km / speed_kmh * 60 + layover_min


def load_links(day_type: str = "weekday") -> pd.DataFrame:
    """区間の中点の座標を付けた、時間帯ごとの所要時間（平日）。"""
    lh = pd.read_parquet(LINK_HOUR)
    lh = lh[(lh.day_type == day_type) & lh.link_m.notna() & (lh.sec > 0)]
    s = C.stops()[["stop_id", "stop_lat", "stop_lon"]]
    a = s.rename(columns={"stop_id": "from_stop", "stop_lat": "la", "stop_lon": "oa"})
    b = s.rename(columns={"stop_id": "to_stop", "stop_lat": "lb", "stop_lon": "ob"})
    lh = lh.astype({"from_stop": str, "to_stop": str}).merge(a, on="from_stop").merge(b, on="to_stop")
    return lh.assign(lat=(lh.la + lh.lb) / 2, lon=(lh.oa + lh.ob) / 2)[["hr", "lat", "lon", "link_m", "sec"]]
