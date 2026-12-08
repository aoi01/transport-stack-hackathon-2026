"""問題4: フィーダーバスを付けるメトロ駅を選ぶ（要項 3.1「駅は自分で選び、理由を示す」）。

需要 D_s     = 平日 1 日の入場 + 出場（DMRC の Hourly Footfall、2024-09〜2025-02 の平日の平均）
既存の供給 B_s = 駅から RADIUS_M 以内のバス停に平日 1 日に止まるバスの便（バスの GTFS の stop_times）
不足の度合い g_s = D_s / (1 + B_s) … バス 1 便あたりのメトロ利用者。大きいほどバスが足りない
選ぶ駅 = D_s ≥ MIN_DEMAND の駅を g_s の大きい順に、台数（約 500 台）÷ 1 駅あたりの台数 の数だけ

カバー最大化の版（exp/p4-max-coverage）: MIN_DEMAND = 1 で、デリー市内の需要 > 0 の駅すべて（183 駅。需要の最小は
約 1,100 なので 1 以上 = 0 より大きい）を候補にする。本番（main）は 2 万で、客の少ない駅を外していた（AMA の評価の例
「客の少ない駅に高頻度の便を出さない（効率）」に合わせるため）。この版は最低限の運行を 30 分間隔にし、
客の少ない駅にも 30 分間隔の便だけを出す（docs/p4_max_coverage.md）。
どの駅の組でも動くように、python -m tsh.p4_stations [駅名 ...] で駅を指定することもできる。
"""
from __future__ import annotations

import json
import sys

import numpy as np
import pandas as pd

from . import common as C

RADIUS_M = 500
MIN_DEMAND = 1               # 平日 1 日の入場 + 出場がこれ以上（= 需要 > 0）。本番（main）は 20_000
FLEET = 500
BUSES_PER_STATION = 8        # 目安（路線 2〜3 本 × 10 分間隔に足りる台数）。選ぶ駅の数 = FLEET // これ
# 駅の表: この版（カバー最大化）は data/processed_v2/p4_maxcov_oneway に書き、読むときはそこに無ければ前の p4 を読む
OUT = C.PROCESSED / "p4_maxcov_oneway"
TABLE = OUT / "station_table.parquet" if (OUT / "station_table.parquet").exists() else \
    C.PROCESSED / "p4" / "station_table.parquet"
RESULTS = C.RESULTS / "p4"


def _xy(lat, lon) -> np.ndarray:
    return np.c_[np.asarray(lat) * C.M_PER_DEG_LAT, np.asarray(lon) * C.M_PER_DEG_LNG]


def bus_departures_near(stations: pd.DataFrame, stops: pd.DataFrame, radius_m: float = RADIUS_M) -> pd.DataFrame:
    """駅ごとに、半径 radius_m 以内のバス停の数と、そこに止まる便の合計。
    stations: stop_id, stop_lat, stop_lon / stops: stop_id, stop_lat, stop_lon, departures"""
    from scipy.spatial import cKDTree
    tree = cKDTree(_xy(stops.stop_lat, stops.stop_lon))
    hits = tree.query_ball_point(_xy(stations.stop_lat, stations.stop_lon), r=radius_m)
    dep = stops.departures.to_numpy()
    return pd.DataFrame({"bus_stops": [len(h) for h in hits],
                         "bus_departures": [int(dep[h].sum()) for h in hits]}, index=stations.stop_id.to_numpy())


def in_area(stations: pd.DataFrame, area) -> pd.Series:
    """駅が area（shapely の Polygon、経度・緯度）の中にあるか。"""
    from shapely import contains_xy
    return pd.Series(contains_xy(area, stations.stop_lon.to_numpy(), stations.stop_lat.to_numpy()),
                     index=stations.index)


def delhi_boundary():
    """デリー市（NCT of Delhi）の境界。バスの GTFS（DTC・クラスター）と道路網はこの中だけなので、駅もこの中に限る
    （市の外の駅は「バスが 0 便」に見えるが、データが無いだけ）。OSM から取り、data/raw/osm にとっておく。"""
    import geopandas as gpd
    path = C.ROOT / "data/raw/osm/delhi_boundary.geojson"
    if not path.exists():
        import osmnx as ox
        ox.settings.cache_folder = str(C.ROOT / "data/raw/osm_cache")
        ox.geocode_to_gdf("National Capital Territory of Delhi, India").to_file(path, driver="GeoJSON")
    return gpd.read_file(path).geometry.iloc[0]


def rank(df: pd.DataFrame, min_demand: float = MIN_DEMAND) -> pd.DataFrame:
    """需要 demand と既存の便 bus_departures から、不足の度合い gap の大きい順。需要の少ない駅は外す。"""
    x = df[df.demand >= min_demand].copy()
    x["gap"] = x.demand / (1.0 + x.bus_departures)
    return x.sort_values("gap", ascending=False).reset_index(drop=True)


def select(ranked: pd.DataFrame, fleet: int = FLEET, buses_per_station: int = BUSES_PER_STATION) -> pd.DataFrame:
    if buses_per_station <= 0:
        raise ValueError("buses_per_station は正")
    return ranked.head(max(1, fleet // buses_per_station)).reset_index(drop=True)


def station_table() -> pd.DataFrame:
    """DMRC の駅ごとの需要と、周りの既存のバスの便。"""
    from . import metro as M
    from . import metro_estimate as E
    gtfs = M.load_gtfs()
    ff, _, _ = E.load_inputs(gtfs)
    stations = gtfs["stops"][["stop_id", "stop_name", "stop_lat", "stop_lon"]]
    ent, ext = E.weekday_margins(ff, stations.stop_id.tolist())
    demand = (ent.sum() + ext.sum()).rename("demand")
    st = pd.read_csv(C.GTFS / "stop_times.txt", usecols=["stop_id"], dtype={"stop_id": str})
    dep = st.stop_id.value_counts().rename("departures")
    stops = C.stops().merge(dep, left_on="stop_id", right_index=True, how="left").fillna({"departures": 0})
    near = bus_departures_near(stations, stops)
    t = stations.merge(demand, left_on="stop_id", right_index=True).merge(near, left_on="stop_id", right_index=True)
    return t.assign(in_delhi=in_area(t, delhi_boundary()).to_numpy())


def main(argv: list[str]) -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    t = station_table()
    r = rank(t[t.in_delhi])
    chosen = r[r.stop_name.isin(argv[1:])] if len(argv) > 1 else select(r)
    OUT.mkdir(parents=True, exist_ok=True)
    RESULTS.mkdir(parents=True, exist_ok=True)
    t.to_parquet(OUT / "station_table.parquet", index=False)
    chosen.to_csv(RESULTS / "stations_selected.csv", index=False)
    summary = {"stations_with_demand": int((t.demand > 0).sum()), "in_delhi": int(t.in_delhi.sum()),
               "eligible_min_demand": int(len(r)),
               "selected": int(len(chosen)), "rule": f"gap = demand / (1 + bus departures within {RADIUS_M} m)",
               "selected_demand_share_%": round(float(chosen.demand.sum() / t.demand.sum() * 100), 1)}
    (RESULTS / "stations_summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=1),
                                                   encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=1))
    print(chosen[["stop_name", "demand", "bus_stops", "bus_departures", "gap"]].round(1).head(25).to_string())


if __name__ == "__main__":
    main(sys.argv)
