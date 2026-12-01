"""問題5の成果物の表: 区間 × 向き × 時間帯の車内人数と混み具合（バスとメトロで同じ列）。

列（COLUMNS）:
  mode（bus / metro）, line（路線。バスは 8、メトロは BLUE）, direction（バスは UP/DOWN、メトロは空）, route_id,
  from_stop_id, from_stop, to_stop_id, to_stop, day_type, hour,
  vehicles_per_hour（その時間帯に区間を通った便・列車の 1 日あたりの数）,
  load_per_vehicle（1 便・1 列車あたりの車内人数の中央の推定）, load_low, load_high（全体の量の仮定による幅）,
  capacity, fullness（load_per_vehicle / capacity）, level（seats ≤ 0.5 < standing ≤ 1.0 < crowded）,
  capped（バスで 1 台 100 人を超えたので頭打ちにしたマス。多くは GPS で見えた便が少ない時間帯の見かけの値）,
  n_obs（推定に使った券の枚数。メトロは空）, confidence

バスの幅（tsh.bus_scaling の結果。全体の量は手元のデータでは 1 つに決められない）:
  low = ブリーフの捕捉率 4%、central = 3.5%（Phase 1 と同じ）、high = 公表値（2023 年 1 日 414 万人）に合わせた係数
バスの定員 BUS_CAPACITY = 70（12m 車の座席 35 + 立席 35。半分の 35 人までを「座れる」にすると Phase 1 の区切りと合う）。

使い方: python -m tsh.p5_output bus   → data/processed_v2/p5/bus_segments.parquet と results の上位の区間
"""
from __future__ import annotations

import html
import json
import re
import sys

import numpy as np
import pandas as pd

from . import common as C
from . import metro as M

BUS_CAPACITY = 70.0
BUS_CRUSH = 100.0        # 1 台に乗れる上限の目安（tsh.crowding.CRUSH と同じ）。超えたマスは頭打ちにして capped
MIN_VEHICLES_TOP = 2.0   # 上位の区間の一覧では、1 時間に 2 便未満のマスを外す（分母が小さすぎる見かけの混雑）
COLUMNS = ["mode", "line", "direction", "route_id", "from_stop_id", "from_stop", "to_stop_id", "to_stop",
           "day_type", "hour", "vehicles_per_hour", "load_per_vehicle", "load_low", "load_high",
           "capacity", "fullness", "level", "capped", "n_obs", "confidence"]
OUT = C.PROCESSED / "p5"
_DIR = re.compile(r"^(.*?)(UP|DOWN)$")


def split_direction(short_name: str) -> tuple[str, str]:
    """バスの route_short_name（8UP、102ADOWN）を路線と向きに分ける。"""
    m = _DIR.match(str(short_name).strip())
    return (m.group(1), m.group(2)) if m else (str(short_name).strip(), "")


def bus_segments(cells: pd.DataFrame, pattern: pd.DataFrame, factors: dict[str, float],
                 days_per_type: dict[str, int]) -> pd.DataFrame:
    """tsh.crowding のマス（route_id, seq, day_type, hr, sample_per_trip, trips_total, n_tickets, confidence）を
    成果物の表にする。factors: low / central / high の拡大係数（low ≤ central ≤ high）。"""
    lo, mid, hi = (float(factors[k]) for k in ("low", "central", "high"))
    if not lo <= mid <= hi:
        raise ValueError(f"係数は low ≤ central ≤ high: {factors}")
    p = pattern[["route_id", "seq", "stop_id", "stop_name", "route_short_name"]]
    nxt = p[["route_id", "seq", "stop_id", "stop_name"]].assign(seq=lambda d: d.seq - 1).rename(
        columns={"stop_id": "to_stop_id", "stop_name": "to_stop"})
    # tsh.crowding のマスにも停留所の列があるので、パターンの側を使う
    base = cells.drop(columns=[c for c in ("stop_id", "stop_name", "route_short_name") if c in cells])
    x = (base.merge(p, on=["route_id", "seq"], how="inner")
         .merge(nxt, on=["route_id", "seq"], how="inner"))
    line_dir = x.route_short_name.map(split_direction)
    raw = x.sample_per_trip * mid
    load = raw.clip(upper=BUS_CRUSH)
    fullness = load / BUS_CAPACITY
    ndays = x.day_type.map(days_per_type).astype(float)
    out = pd.DataFrame({
        "mode": "bus", "line": [a for a, _ in line_dir], "direction": [b for _, b in line_dir],
        "route_id": x.route_id.astype(str), "from_stop_id": x.stop_id.astype(str), "from_stop": x.stop_name,
        "to_stop_id": x.to_stop_id.astype(str), "to_stop": x.to_stop, "day_type": x.day_type,
        "hour": x.hr.astype(int), "vehicles_per_hour": x.trips_total / ndays,
        "load_per_vehicle": load, "load_low": (x.sample_per_trip * lo).clip(upper=BUS_CRUSH),
        "load_high": (x.sample_per_trip * hi).clip(upper=BUS_CRUSH),
        "capacity": BUS_CAPACITY, "fullness": fullness, "level": fullness.map(M.crowding_level),
        "capped": raw > BUS_CRUSH,
        "n_obs": x.n_tickets.astype(float), "confidence": x.confidence,
    })
    return out[COLUMNS].reset_index(drop=True)


def metro_segments(seg: pd.DataFrame, names: dict, day_type: str) -> pd.DataFrame:
    """tsh.metro.per_train の出力（line, from_stop, to_stop, hour, trains, load_per_train, capacity, fullness, level）
    を成果物の表にする。names: 駅 ID → 駅名。"""
    out = pd.DataFrame({
        "mode": "metro", "line": seg.line, "direction": "", "route_id": seg.line,
        "from_stop_id": seg.from_stop.astype(str), "from_stop": seg.from_stop.map(names),
        "to_stop_id": seg.to_stop.astype(str), "to_stop": seg.to_stop.map(names), "day_type": day_type,
        "hour": seg.hour.astype(int), "vehicles_per_hour": seg.trains,
        "load_per_vehicle": seg.load_per_train, "load_low": seg.load_per_train, "load_high": seg.load_per_train,
        "capacity": seg.capacity, "fullness": seg.fullness, "level": seg.level,
        "capped": seg["capped"] if "capped" in seg else False,
        "n_obs": np.nan, "confidence": "",
    })
    return out[COLUMNS].reset_index(drop=True)


def top_segments(df: pd.DataFrame, n: int = 20, day_type: str = "weekday",
                 confidence: tuple[str, ...] = ("高",)) -> pd.DataFrame:
    """路線（と向き）ごとに最も混む区間・時間帯を 1 つ取り、混み具合の大きい順に n 件。
    バスは券の多いマス（信頼度「高」）だけ。メトロは信頼度が空なので全部。1 時間に 2 便未満のマスは外す。"""
    x = df[(df.day_type == day_type) & ((df["mode"] == "metro") | df.confidence.isin(confidence))
           & (df.vehicles_per_hour >= MIN_VEHICLES_TOP)]
    # 上限で頭打ちのマスが並ぶので、同じ混み具合なら券の多い（確かな）順
    x = x.sort_values(["fullness", "n_obs"], ascending=False).drop_duplicates(["mode", "line", "direction"])
    return x.head(n).reset_index(drop=True)


GEO_PROPS = ["mode", "line", "direction", "from_stop", "to_stop", "day_type", "hour", "vehicles_per_hour",
             "load_per_vehicle", "load_low", "load_high", "fullness", "level", "capped", "n_obs", "confidence"]


def to_geojson(df: pd.DataFrame, coords: dict) -> dict:
    """区間を線（GeoJSON の LineString）にして、混み具合を属性に付ける。coords: 停留所 ID → (緯度, 経度)。
    座標の無い区間は外す。地図（Leaflet など）で level や fullness で色を付けて使う。"""
    feats = []
    for r in df.to_dict(orient="records"):
        a, b = coords.get(r.get("from_stop_id")), coords.get(r.get("to_stop_id"))
        if a is None or b is None:
            continue
        props = {k: (None if isinstance(v, float) and np.isnan(v) else (v.item() if hasattr(v, "item") else v))
                 for k, v in r.items() if k in GEO_PROPS}
        feats.append({"type": "Feature", "properties": props,
                      "geometry": {"type": "LineString",
                                   "coordinates": [[float(a[1]), float(a[0])], [float(b[1]), float(b[0])]]}})
    return {"type": "FeatureCollection", "features": feats}


def route_heatmap(df: pd.DataFrame, route_id: str, day_type: str, path) -> None:
    """1 つの路線（向き）の区間 × 時間帯の混み具合の図（PNG）。"""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    x = df[(df.route_id == route_id) & (df.day_type == day_type)]
    order = x.drop_duplicates("from_stop_id")[["from_stop_id", "from_stop"]]
    grid = x.pivot_table(index="from_stop_id", columns="hour", values="fullness").reindex(order.from_stop_id)
    fig, ax = plt.subplots(figsize=(9, max(3, 0.18 * len(grid))))
    im = ax.imshow(grid.to_numpy(), aspect="auto", cmap="YlOrRd", vmin=0, vmax=BUS_CRUSH / BUS_CAPACITY)
    ax.set_xticks(range(len(grid.columns)), [str(h) for h in grid.columns])
    # GTFS の停留所名に HTML の書き方（&amp;）が混ざっているので戻す
    ax.set_yticks(range(len(grid)), [html.unescape(str(s))[:28] for s in order.from_stop], fontsize=6)
    line = x.line.iloc[0] if len(x) else route_id
    direction = x.direction.iloc[0] if len(x) else ""
    ax.set_title(f"Bus {line} {direction}: load / capacity by segment and hour ({day_type})")
    ax.set_xlabel("Hour (IST)")
    fig.colorbar(im, ax=ax, label="load / capacity (70)")
    fig.tight_layout()
    fig.savefig(path, dpi=130)
    plt.close(fig)


def _bus_factors() -> dict[str, float]:
    """係数の幅。high は 1 か月の券の 1 日平均を公表値で割った捕捉率から（tsh.validate_p2.ridership と同じ）。"""
    from .crowding import build_tickets
    from .validate_p2 import OFFICIAL_DAILY_RIDERS
    tk = build_tickets()
    share = float(tk.groupby("date").pax.sum().mean()) / OFFICIAL_DAILY_RIDERS
    return {"low": 1 / 0.04, "central": 1 / 0.035, "high": 1 / share}


def main(argv: list[str]) -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    cmd = argv[1] if len(argv) > 1 else "bus"
    if cmd != "bus":
        raise SystemExit(f"使い方: python -m tsh.p5_output bus（未知のコマンド: {cmd}）")
    cells = pd.read_parquet(C.PROCESSED / "all" / "crowding.parquet")
    days = C.TRAIN_DAYS + C.TEST_DAYS
    per_type = pd.Series([C.day_type(d) for d in days]).value_counts().to_dict()
    factors = _bus_factors()
    out = bus_segments(cells, C.patterns(), factors, per_type)
    OUT.mkdir(parents=True, exist_ok=True)
    out.to_parquet(OUT / "bus_segments.parquet", index=False)
    top = top_segments(out, n=20)
    C.RESULTS.mkdir(parents=True, exist_ok=True)
    top.to_csv(C.RESULTS / "p5_bus_top_segments_weekday.csv", index=False)
    summary = {
        "rows": int(len(out)), "routes": int(out.route_id.nunique()),
        "days": f"{days[0]}〜{days[-1]}", "days_per_type": per_type,
        "factors": {k: round(v, 1) for k, v in factors.items()},
        "level_share_weekday_high_conf_%": {k: round(v * 100, 1) for k, v in out[
            (out.day_type == "weekday") & (out.confidence == "高")].level.value_counts(normalize=True).items()},
    }
    # 地図用: 平日 8 時台の区間（data の下。停留所名を含む行単位のデータなのでコミットしない）
    pat = C.patterns()
    coords = dict(zip(pat.stop_id.astype(str), zip(pat.stop_lat, pat.stop_lon, strict=True), strict=True))
    am = out[(out.day_type == "weekday") & (out.hour == 8)]
    (OUT / "bus_segments_weekday_08.geojson").write_text(json.dumps(to_geojson(am, coords), ensure_ascii=False),
                                                       encoding="utf-8")
    if len(top):
        route_heatmap(out, top.route_id.iloc[0], "weekday", C.RESULTS / "p5_bus_heatmap_top_route.png")
    (C.RESULTS / "p5_bus_segments_summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=1))
    print(top[["line", "direction", "from_stop", "to_stop", "hour", "vehicles_per_hour", "load_per_vehicle",
               "load_low", "load_high", "fullness", "level", "capped", "n_obs"]].round(1).to_string())


if __name__ == "__main__":
    main(sys.argv)
