"""問題4: 前提（仮定）を 1 つずつ変えたとき、計画の結果がどう変わるか（感度分析）。

  python -m tsh.p4_sensitivity run <名前>   前提を 1 つ変えて build + metrics → results/p4/sensitivity/runs/<名前>.json
  python -m tsh.p4_sensitivity collect      runs/*.json をまとめる → results/p4/sensitivity/sensitivity.{csv,json}
  python -m tsh.p4_sensitivity list         前提の変え方の一覧

ほかのモジュールの既定値は書き換えない。実行中だけモジュールの定数を差し替え、終わったら元に戻す（apply）。
  feeder_share   p4_plan.FEEDER_SHARE（駅の乗降のうちフィーダーを使う割合 α）
  range_km       p4_schedule.schedule_route の range_km（既定の引数は定義の時に決まるので、包んで渡す）
  charger_kw     p4_schedule.CHARGER_KW（_simulate が実行時に読む）
  walk_m         p4_routes.WALK_M と covered の半径。既存のバス停から歩ける人（served）も同じ距離で数え直す
  max_copy       p4_plan.MAX_COPY（既存の 1 系統（上り・下りをまとめる）と同じ道を通ってよい割合の上限）
  fleet          p4_plan.FLEET（バスの台数）
  base_share     p4_plan.BASE_SHARE（路線網の段で、最低限の 30 分間隔の運行に使ってよい台数の割合）

新しくバスが使える人は、デリー市の境界の中だけでも数える（市の外の NCR には GTFS のバス停が無く、
「今バスが無い人」に見えるため）。
"""
from __future__ import annotations

import contextlib
import dataclasses
import functools
import hashlib
import json
import sys
from dataclasses import dataclass

import numpy as np
import pandas as pd
from scipy.spatial import cKDTree

from . import p4_fleet as F
from . import p4_plan as P
from . import p4_routes as R
from . import p4_schedule as S

OUT = P.RESULTS / "sensitivity"
RUNS = OUT / "runs"
BASE = {"feeder_share": P.FEEDER_SHARE, "range_km": F.RANGE_KM, "charger_kw": F.CHARGER_KW,
        "walk_m": float(R.WALK_M), "max_copy": P.MAX_COPY, "fleet": float(P.FLEET), "base_share": P.BASE_SHARE}


@dataclass(frozen=True)
class Variant:
    name: str
    param: str | None = None       # None なら今の計画そのもの（基準）
    value: float | None = None


VARIANTS = [
    Variant("baseline"),
    Variant("alpha_0.10", "feeder_share", 0.10), Variant("alpha_0.25", "feeder_share", 0.25),
    Variant("range_80", "range_km", 80.0), Variant("range_120", "range_km", 120.0),
    Variant("range_160", "range_km", 160.0),
    Variant("charger_60", "charger_kw", 60.0), Variant("charger_150", "charger_kw", 150.0),
    Variant("walk_300", "walk_m", 300.0), Variant("walk_500", "walk_m", 500.0),
    Variant("copy_0.5", "max_copy", 0.5), Variant("copy_0.9", "max_copy", 0.9),
    Variant("fleet_400", "fleet", 400.0), Variant("fleet_600", "fleet", 600.0),
    Variant("base_share_0.6", "base_share", 0.6), Variant("base_share_0.8", "base_share", 0.8),
]


def variant(name: str) -> Variant:
    for v in VARIANTS:
        if v.name == name:
            return v
    raise ValueError(f"知らない前提の変え方: {name}（{', '.join(v.name for v in VARIANTS)}）")


def _patches(param: str, value: float) -> list[tuple[object, str, object]]:
    """(モジュール, 名前, 新しい値) の一覧。"""
    if param == "feeder_share":
        return [(P, "FEEDER_SHARE", float(value))]
    if param == "range_km":
        return [(F, "RANGE_KM", float(value)),
                (S, "schedule_route", functools.partial(S.schedule_route, range_km=float(value)))]
    if param == "charger_kw":
        return [(F, "CHARGER_KW", float(value)), (S, "CHARGER_KW", float(value))]
    if param == "walk_m":
        return [(R, "WALK_M", float(value)),
                (R, "covered", functools.partial(R.covered, radius_m=float(value)))]
    if param == "max_copy":
        return [(P, "MAX_COPY", float(value))]
    if param == "fleet":
        return [(P, "FLEET", int(value))]
    if param == "base_share":
        return [(P, "BASE_SHARE", float(value))]
    raise ValueError(f"変えられない前提: {param}")


@contextlib.contextmanager
def apply(v: Variant):
    """v の前提だけを差し替えて、抜けるときに必ず元に戻す。"""
    patches = _patches(v.param, v.value) if v.param else []
    saved = [(mod, name, getattr(mod, name)) for mod, name, _ in patches]
    try:
        for mod, name, new in patches:
            setattr(mod, name, new)
        yield
    finally:
        for mod, name, old in reversed(saved):
            setattr(mod, name, old)


def served_flags(pop_xy: np.ndarray, stop_xy: np.ndarray, radius_m: float) -> np.ndarray:
    """人口のマスのうち、既存のバス停から radius_m 以内のもの（p4_data.load_population と同じ数え方）。"""
    d, _ = cKDTree(stop_xy).query(pop_xy, k=1)
    return d <= radius_m


def with_walk(ctx: P.Context, walk_m: float) -> P.Context:
    """歩く距離を変えるときは、「今バスが使える人」も同じ距離で数え直す（共有のキャッシュは書き換えない）。"""
    stops = P.C.stops()
    sxy = P.DATA.to_utm(stops.stop_lon, stops.stop_lat)
    served = served_flags(np.c_[ctx.pop.x, ctx.pop.y], sxy, walk_m)
    return dataclasses.replace(ctx, pop=ctx.pop.assign(served=served))


def in_area(pop_xy: np.ndarray, area_utm) -> np.ndarray:
    """人口のマス（UTM の x, y）のうち、area（UTM の Polygon）の中のもの。"""
    from shapely import contains_xy
    return contains_xy(area_utm, pop_xy[:, 0], pop_xy[:, 1])


def delhi_mask(ctx: P.Context) -> np.ndarray:
    import geopandas as gpd
    area = gpd.GeoSeries([P.ST.delhi_boundary()], crs="EPSG:4326").to_crs(P.DATA.UTM).iloc[0]
    return in_area(np.c_[ctx.pop.x, ctx.pop.y], area)


def cover_mask(ctx: P.Context, net: dict) -> np.ndarray:
    """どれかのフィーダーのバス停から WALK_M 以内の人口のマス（P.metrics と同じ数え方）。"""
    allxy = np.c_[ctx.pop.x, ctx.pop.y]
    cover = np.zeros(len(ctx.pop), bool)
    for p in net["plans"]:
        for r in p["routes"]:
            d, _ = cKDTree(r["stops"]).query(allxy, k=1)
            cover |= d <= R.WALK_M
    return cover


def _sig(nodes: list) -> str:
    return hashlib.md5(str(list(nodes)).encode()).hexdigest()[:12]


def summarise(ctx: P.Context, net: dict, v: Variant, in_delhi: np.ndarray | None = None) -> dict:
    """metrics に、電池の最小の残り・制約をすべて満たすか・路線の道筋と台数（基準と比べる用）を足す。"""
    m = P.metrics(ctx, net)
    buses = net["peak"].set_index("route").buses
    routes = {r["name"]: {"sig": _sig(r["nodes"]), "buses": int(buses.get(r["name"], 0)),
                          "length_km": round(r["length_m"] / 1000, 3), "copy": round(r["copy"], 3),
                          "copy_line": round(r["copy_line"], 3)}
              for p in net["plans"] for r in p["routes"]}
    worst_head = max((b.cycle_min / max(b.buses, 1) for s in net["sched"].values() for b in s.bands), default=0.0)
    # 台数（ピーク）が FLEET に収まるかも確かめる（p4_fleet.allocate_buses は端に固定した路線が多いと超えることがある）
    copy_key = "copy_line" if net["strategy"].copy_merge_directions else "copy"
    ok = (m["all_range_ok"] and worst_head <= F.MAX_HEADWAY + 1e-9 and m["buses_peak"] <= P.FLEET
          and all(r["length_km"] <= R.MAX_M / 1000 + 1e-6 and r[copy_key] <= P.MAX_COPY + 1e-9
                  for r in routes.values()))
    unserved = float(ctx.pop["pop"][~ctx.pop.served].sum())
    w = ctx.pop["pop"].to_numpy()
    new = cover_mask(ctx, net) & ~ctx.pop.served.to_numpy()
    inside = np.ones(len(w), bool) if in_delhi is None else in_delhi
    return m | {"variant": v.name, "param": v.param or "-", "value": v.value,
                "min_km_left": round(min((s.min_km_left for s in net["sched"].values()), default=0.0), 1),
                "worst_headway_min": round(worst_head, 1), "all_constraints_met": bool(ok),
                "delhi_people_without_bus": round(unserved),
                "people_newly_served_inside_delhi": round(float(w[new & inside].sum())),
                "people_without_bus_inside_delhi": round(float(w[~ctx.pop.served.to_numpy() & inside].sum())),
                "routes_detail": routes}


def compare_routes(base: dict, other: dict) -> dict:
    """基準と同じ道筋の路線の割合と、同じ道筋の路線で台数（ピーク）まで同じか。"""
    bs = {r["sig"]: r["buses"] for r in base.values()}
    os_ = {r["sig"]: r["buses"] for r in other.values()}
    same = set(bs) & set(os_)
    return {"same_routes_as_baseline": len(same) == len(bs) == len(os_),
            "routes_kept_from_baseline_%": round(len(same) / max(len(bs), 1) * 100, 1),
            "same_buses_per_route": len(same) == len(bs) == len(os_) and all(bs[k] == os_[k] for k in same)}


COLUMNS = ["variant", "param", "value", "stations_with_routes", "routes", "loops", "buses_peak",
           "people_newly_served", "newly_served_vs_baseline_%", "people_newly_served_inside_delhi",
           "delhi_people_without_bus", "people_without_bus_inside_delhi", "mean_wait_min",
           "wait_vs_baseline_%", "mean_wait_riders_min", "mean_wait_newly_served_min", "riders_daily_total_mid",
           "max_peak_load_factor", "all_range_ok", "min_km_left", "chargers_total", "worst_headway_min",
           "all_constraints_met", "routes_kept_from_baseline_%", "same_routes_as_baseline", "same_buses_per_route"]


def table(runs: list[dict]) -> pd.DataFrame:
    """1 回ずつの結果を、基準との差をつけた表にする（VARIANTS の並び）。"""
    by = {r["variant"]: r for r in runs}
    if "baseline" not in by:
        raise ValueError("基準（baseline）の結果が無い")
    base = by["baseline"]
    order = [v.name for v in VARIANTS if v.name in by] + sorted(set(by) - {v.name for v in VARIANTS})
    rows = []
    for name in order:
        r = by[name]
        row = {k: v for k, v in r.items() if k != "routes_detail"}
        row["newly_served_vs_baseline_%"] = round(r["people_newly_served"] / base["people_newly_served"] * 100 - 100, 1)
        row["wait_vs_baseline_%"] = round(r["mean_wait_min"] / base["mean_wait_min"] * 100 - 100, 1)
        rows.append(row | compare_routes(base["routes_detail"], r["routes_detail"]))
    return pd.DataFrame(rows).reindex(columns=COLUMNS)


def run(name: str) -> dict:
    v = variant(name)
    ctx = P.load_context()
    if v.param == "walk_m":
        ctx = with_walk(ctx, v.value)
    with apply(v):
        out = summarise(ctx, P.build(ctx), v, in_delhi=delhi_mask(ctx))
    RUNS.mkdir(parents=True, exist_ok=True)
    (RUNS / f"{name}.json").write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    return out


def collect() -> pd.DataFrame:
    runs = [json.loads(p.read_text(encoding="utf-8")) for p in sorted(RUNS.glob("*.json"))]
    df = table(runs)
    df.to_csv(OUT / "sensitivity.csv", index=False)
    (OUT / "sensitivity.json").write_text(
        json.dumps({"baseline_assumptions": BASE, "runs": df.to_dict(orient="records")}, ensure_ascii=False,
                   indent=1), encoding="utf-8")
    return df


def main(argv: list[str]) -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    cmd = argv[0] if argv else "list"
    if cmd == "run" and len(argv) == 2:
        out = run(argv[1])
        print(json.dumps({k: v for k, v in out.items() if k != "routes_detail"}, ensure_ascii=False), flush=True)
    elif cmd == "collect":
        print(collect().to_string(index=False))
    elif cmd == "list":
        print("\n".join(v.name for v in VARIANTS))
    else:
        raise SystemExit("使い方: python -m tsh.p4_sensitivity run <名前> | collect | list")


if __name__ == "__main__":
    main(sys.argv[1:])
