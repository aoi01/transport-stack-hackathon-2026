"""問題5の成果物の表: 区間 × 向き × 時間帯の車内人数と混み具合（バスとメトロで同じ列）。

列（COLUMNS）:
  mode（bus / metro）, line（路線。バスは 8、メトロは BLUE）, direction（バスは UP/DOWN、メトロは空）, route_id,
  from_stop_id, from_stop, to_stop_id, to_stop, day_type, hour,
  vehicles_per_hour（その時間帯に区間を通った便・列車の 1 日あたりの数）,
  load_per_vehicle（1 便・1 列車あたりの車内人数の中心の推定）,
  load_low, load_high（仮定の幅。下の「3 層」）, load_day_low, load_day_high（日ごとの幅。メトロのみ）,
  capacity, fullness（load_per_vehicle / capacity）, level（座席の分まで seats、定員まで standing、超えると crowded）,
  capped（詰め込みの上限を超えたので頭打ちにしたマス。多くは便が少ない時間帯の見かけの値）,
  n_obs（推定に使った券の枚数。メトロは空）, confidence, period（推定に使った期間）

数は 3 層で示す（docs/p5_root_cause_ja.md 4 章）: 中心（load_per_vehicle）、日ごとの幅（load_day_*）、
仮定の幅（load_low / load_high）。「定員超え 0」のような 1 つの数だけでは書かない。

バスの仮定の幅: 全体の量（low = ブリーフの捕捉率 4%、central = 3.5%、high = 公表値（2023 年 1 日 414 万人）に
  合わせた係数）× 時間帯の取り込み率の場合分け（TOD_RANGE）。
バスの定員: 路線ごとに、GPS で走った車両の型（9 m / 12 m）の割合で混ぜる（tsh.bus_capacity）。
  以前は一律 70 人・上限 100 人だった。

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

BUS_CAPACITY = 70.0       # 路線の定員が渡されないときの値（以前の一律の定員）
BUS_CRUSH = 100.0        # 同じく、1 台に乗れる上限の目安
MIN_VEHICLES_TOP = 2.0   # 上位の区間の一覧では、1 時間に 2 便未満のマスを外す（分母が小さすぎる見かけの混雑）
# 時間帯の取り込み率の場合分け（本当の人数 ÷ いまの推定）。e チケットは朝のピークに偏る（8〜9 時は 13〜14 時の
# 5.47 倍、メトロの入口は 1.7〜1.8 倍）。朝を 15〜20% 過大、昼を 1.3〜1.7 倍過小に見せている見込み（未検証。
# docs/p5_root_cause_ja.md 3.2）。補正なし（1.0）も幅に入れる
TOD_RANGE = {**{h: (0.80, 1.0) for h in (8, 9, 10)}, **{h: (1.0, 1.7) for h in range(11, 17)}}
BUS_PERIOD = "2026-10"
COLUMNS = ["mode", "line", "direction", "route_id", "from_stop_id", "from_stop", "to_stop_id", "to_stop",
           "day_type", "hour", "vehicles_per_hour", "load_per_vehicle", "load_low", "load_high",
           "load_day_low", "load_day_high", "capacity", "fullness", "level", "capped", "n_obs", "confidence",
           "period"]
TOP_TITLE_BUS = "本数の多い便で定員を超えそうな区間（影響を受ける人の多い順）"
# docs/p5_root_cause_ja.md 3.5 で、定員の直し方・取り込み率の補正のどれでも定員超えに残った 11 件（路線, 向き, 時）
REPORT_ROBUST_11 = (("729", "UP", 9), ("502", "DOWN", 8), ("525STL", "DOWN", 8), ("78", "UP", 9), ("578", "DOWN", 8),
                    ("711", "UP", 8), ("543A", "DOWN", 19), ("525STL", "DOWN", 18), ("473", "UP", 19),
                    ("778", "UP", 19), ("764", "UP", 19))
OUT = C.PROCESSED / "p5"
_DIR = re.compile(r"^(.*?)(UP|DOWN)$")


def split_direction(short_name: str) -> tuple[str, str]:
    """バスの route_short_name（8UP、102ADOWN）を路線と向きに分ける。"""
    m = _DIR.match(str(short_name).strip())
    return (m.group(1), m.group(2)) if m else (str(short_name).strip(), "")


def tod_range(hours: pd.Series) -> tuple[np.ndarray, np.ndarray]:
    lo = hours.map(lambda h: TOD_RANGE.get(int(h), (1.0, 1.0))[0]).to_numpy(float)
    hi = hours.map(lambda h: TOD_RANGE.get(int(h), (1.0, 1.0))[1]).to_numpy(float)
    return lo, hi


def bus_segments(cells: pd.DataFrame, pattern: pd.DataFrame, factors: dict[str, float],
                 days_per_type: dict[str, int], capacity: pd.DataFrame | None = None,
                 period: str = BUS_PERIOD) -> pd.DataFrame:
    """tsh.crowding のマス（route_id, seq, day_type, hr, sample_per_trip, trips_total, n_tickets, confidence）を
    成果物の表にする。factors: low / central / high の拡大係数（low ≤ central ≤ high）。
    capacity: route_id, capacity, seats, crush（tsh.bus_capacity）。無い路線・None は BUS_CAPACITY / BUS_CRUSH。"""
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
    if capacity is not None:
        c = capacity.assign(route_id=capacity.route_id.astype(str)).set_index("route_id")
        rid = x.route_id.astype(str)
        cap = rid.map(c.capacity).fillna(BUS_CAPACITY).to_numpy(float)
        seats = rid.map(c.seats).fillna(BUS_CAPACITY / 2).to_numpy(float)
        crush = rid.map(c.crush).fillna(BUS_CRUSH).to_numpy(float)
    else:
        cap = np.full(len(x), BUS_CAPACITY)
        seats = cap / 2
        crush = np.full(len(x), BUS_CRUSH)
    line_dir = x.route_short_name.map(split_direction)
    raw = (x.sample_per_trip * mid).to_numpy(float)
    load = np.fmin(raw, crush)
    fullness = load / cap
    t_lo, t_hi = tod_range(x.hr)
    ndays = x.day_type.map(days_per_type).astype(float)
    out = pd.DataFrame({
        "mode": "bus", "line": [a for a, _ in line_dir], "direction": [b for _, b in line_dir],
        "route_id": x.route_id.astype(str), "from_stop_id": x.stop_id.astype(str), "from_stop": x.stop_name,
        "to_stop_id": x.to_stop_id.astype(str), "to_stop": x.to_stop, "day_type": x.day_type,
        "hour": x.hr.astype(int), "vehicles_per_hour": x.trips_total / ndays,
        "load_per_vehicle": load,
        "load_low": np.fmin(x.sample_per_trip.to_numpy(float) * lo * t_lo, crush),
        "load_high": np.fmin(x.sample_per_trip.to_numpy(float) * hi * t_hi, crush),
        "load_day_low": np.nan, "load_day_high": np.nan,
        "capacity": cap, "fullness": fullness,
        "level": [M.crowding_level(f, s / c) for f, s, c in zip(fullness, seats, cap, strict=True)],
        "capped": raw > crush,
        "n_obs": x.n_tickets.astype(float), "confidence": x.confidence, "period": period,
        "load_raw": raw,
    })
    return out[COLUMNS + ["load_raw"]].reset_index(drop=True)


def metro_segments(seg: pd.DataFrame, names: dict, day_type: str, period: str = "") -> pd.DataFrame:
    """tsh.metro.per_train の出力（line, from_stop, to_stop, hour, trains, load_per_train, capacity, fullness, level、
    あれば load_low / load_high / load_day_low / load_day_high）を成果物の表にする。names: 駅 ID → 駅名。"""
    def col(name):
        return seg[name] if name in seg else seg.load_per_train

    out = pd.DataFrame({
        "mode": "metro", "line": seg.line, "direction": "", "route_id": seg.line,
        "from_stop_id": seg.from_stop.astype(str), "from_stop": seg.from_stop.map(names),
        "to_stop_id": seg.to_stop.astype(str), "to_stop": seg.to_stop.map(names), "day_type": day_type,
        "hour": seg.hour.astype(int), "vehicles_per_hour": seg.trains,
        "load_per_vehicle": seg.load_per_train, "load_low": col("load_low"), "load_high": col("load_high"),
        "load_day_low": col("load_day_low"), "load_day_high": col("load_day_high"),
        "capacity": seg.capacity, "fullness": seg.fullness, "level": seg.level,
        "capped": seg["capped"] if "capped" in seg else False,
        "n_obs": np.nan, "confidence": "", "period": period,
    })
    return out[COLUMNS].reset_index(drop=True)


def over_capacity_vehicles(df: pd.DataFrame) -> pd.Series:
    """定員を超える便の 1 時間あたりの本数（中心の推定が定員を超えるマスだけ、その時間帯の便の数）。"""
    raw = df["load_raw"] if "load_raw" in df else df.load_per_vehicle
    return df.vehicles_per_hour.where(raw > df.capacity, 0.0)


def top_segments(df: pd.DataFrame, n: int = 20, day_type: str = "weekday",
                 confidence: tuple[str, ...] = ("高",)) -> pd.DataFrame:
    """路線（と向き）ごとに 1 つのマスを取り、上位 n 件。1 時間に 2 便未満のマスは外す。
    バス: 券の多いマス（信頼度「高」）だけ。「定員を超える便の 1 時間あたりの本数」の多い順（影響を受ける人の
      多い順）。混み具合の強さの順ではない（上限に張り付いたマスは強さを比べられない。docs/p5_root_cause_ja.md 3.5）。
      上限に張り付いたマスには capped が付く。
    メトロ: 混み具合の大きい順（信頼度が空なので全部）。"""
    x = df[(df.day_type == day_type) & ((df["mode"] == "metro") | df.confidence.isin(confidence))
           & (df.vehicles_per_hour >= MIN_VEHICLES_TOP)]
    x = x.assign(over_vehicles=over_capacity_vehicles(x))
    bus = x[x["mode"] == "bus"]
    metro = x[x["mode"] == "metro"]
    bus = bus[bus.over_vehicles > 0].sort_values(["over_vehicles", "n_obs"], ascending=False)
    metro = metro.sort_values("fullness", ascending=False)
    x = pd.concat([bus, metro]).drop_duplicates(["mode", "line", "direction"])
    return x.head(n).reset_index(drop=True)


def robust_cells(variants: dict[str, pd.DataFrame], day_type: str = "weekday",
                 confidence: tuple[str, ...] = ("高",)) -> pd.DataFrame:
    """どの場合分け（variants: 名前 → bus_segments の表）でも定員を超える (路線, 向き, 時) の組。
    返り値: line, direction, hour, route_id, over_vehicles（最初の場合分けでの、その時の区間の最大）。"""
    keys = None
    first = None
    for name, df in variants.items():
        x = df[(df.day_type == day_type) & df.confidence.isin(confidence) & (df.vehicles_per_hour >= MIN_VEHICLES_TOP)]
        x = x.assign(over_vehicles=over_capacity_vehicles(x))
        x = x[x.over_vehicles > 0]
        k = set(zip(x.line, x.direction, x.hour, strict=True))
        keys = k if keys is None else keys & k
        if first is None:
            first = x
    if first is None:
        return pd.DataFrame(columns=["line", "direction", "hour", "route_id", "over_vehicles"])
    g = first.groupby(["line", "direction", "hour", "route_id"], as_index=False).over_vehicles.max()
    hit = [(a, b, c) in keys for a, b, c in zip(g.line, g.direction, g.hour, strict=True)]
    return g[hit].sort_values("over_vehicles", ascending=False).reset_index(drop=True)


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


def bus_capacity_table(days) -> pd.DataFrame:
    """路線ごとの定員（tsh.bus_capacity）。GPS の無い路線は、D- 路線なら 9 m、それ以外は 12 m とする。"""
    from . import bus_capacity as B
    cap = B.route_capacity(days)
    r = C.routes()[["route_id", "route_short_name"]].assign(route_id=lambda d: d.route_id.astype(str))
    miss = r[~r.route_id.isin(cap.route_id)]
    share = miss.route_short_name.astype(str).str.startswith(B.NINE_M_PREFIX).astype(float)
    fill = B.mix(pd.Series(share.to_numpy(), index=miss.route_id.to_numpy())).rename_axis("route_id").reset_index()
    return pd.concat([cap, fill.assign(trips=0)], ignore_index=True)


def main(argv: list[str]) -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    cmd = argv[1] if len(argv) > 1 else "bus"
    if cmd != "bus":
        raise SystemExit(f"使い方: python -m tsh.p5_output bus（未知のコマンド: {cmd}）")
    from . import bus_capacity as B
    cells = pd.read_parquet(C.PROCESSED / "all" / "crowding.parquet")
    days = C.TRAIN_DAYS + C.TEST_DAYS
    per_type = pd.Series([C.day_type(d) for d in days]).value_counts().to_dict()
    factors = _bus_factors()
    cap = bus_capacity_table(days)
    period = f"{days[0]}〜{days[-1]}"
    pat = C.patterns()
    out = bus_segments(cells, pat, factors, per_type, capacity=cap, period=period)
    OUT.mkdir(parents=True, exist_ok=True)
    out.drop(columns="load_raw").to_parquet(OUT / "bus_segments.parquet", index=False)
    top = top_segments(out, n=20)
    C.RESULTS.mkdir(parents=True, exist_ok=True)
    top.drop(columns="load_raw").to_csv(C.RESULTS / "p5_bus_top_segments_weekday.csv", index=False)
    # 頑健な組: 路線の定員（中心）、全部 12 m、低い係数（捕捉率 4%）、朝の取り込み率の補正（×0.8）のどれでも定員超え
    twelve = cap.assign(**B.mix(pd.Series(0.0, index=cap.index)).drop(columns="share_9m"))
    low_cells = cells.assign(sample_per_trip=cells.sample_per_trip * np.where(cells.hr.isin(list(TOD_RANGE)),
                                                                              [TOD_RANGE.get(h, (1, 1))[0]
                                                                               for h in cells.hr], 1.0))
    variants = {
        "route_capacity": out,
        "all_12m": bus_segments(cells, pat, factors, per_type, capacity=twelve, period=period),
        "low_factor": bus_segments(cells, pat, {k: factors["low"] for k in ("low", "central", "high")},
                                   per_type, capacity=cap, period=period),
        "tod_low": bus_segments(low_cells, pat, factors, per_type, capacity=cap, period=period),
    }
    robust = robust_cells(variants)
    robust.to_csv(C.RESULTS / "p5_bus_robust_over_capacity.csv", index=False)
    rk = set(zip(robust.line, robust.direction, robust.hour, strict=True))
    wk = out[(out.day_type == "weekday") & (out.confidence == "高")]
    summary = {
        "title_top_table": TOP_TITLE_BUS,
        "rows": int(len(out)), "routes": int(out.route_id.nunique()),
        "period": period, "days_per_type": per_type,
        "factors": {k: round(v, 1) for k, v in factors.items()},
        "tod_range": {str(h): v for h, v in TOD_RANGE.items()},
        "capacity": {"routes": int(len(cap)), "nine_m_vehicles_rule": f"{B.NINE_M_PREFIX} 路線を走った車両",
                     "share_9m_routes_all_9m": int((cap.share_9m >= 0.999).sum()),
                     "share_9m_routes_zero": int((cap.share_9m <= 0.001).sum()),
                     "capacity_median": round(float(cap.capacity.median()), 1)},
        "level_share_weekday_high_conf_%": {k: round(v * 100, 1) for k, v in wk.level.value_counts(
            normalize=True).items()},
        "capped_share_weekday_high_conf_%": round(float(wk.capped.mean() * 100), 1),
        "top_capped": int(top.capped.sum()), "top_rows": int(len(top)),
        "robust_cells": int(len(robust)),
        "report_robust_11_in_robust": {f"{a} {b} {c}": (a, b, c) in rk for a, b, c in REPORT_ROBUST_11},
    }
    # 地図用: 平日 8 時台の区間（data の下。停留所名を含む行単位のデータなのでコミットしない）
    coords = dict(zip(pat.stop_id.astype(str), zip(pat.stop_lat, pat.stop_lon, strict=True), strict=True))
    am = out[(out.day_type == "weekday") & (out.hour == 8)]
    (OUT / "bus_segments_weekday_08.geojson").write_text(json.dumps(to_geojson(am, coords), ensure_ascii=False),
                                                       encoding="utf-8")
    if len(top):
        route_heatmap(out, top.route_id.iloc[0], "weekday", C.RESULTS / "p5_bus_heatmap_top_route.png")
    (C.RESULTS / "p5_bus_segments_summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=1))
    print(top[["line", "direction", "from_stop", "to_stop", "hour", "vehicles_per_hour", "over_vehicles",
               "load_per_vehicle", "load_low", "load_high", "capacity", "fullness", "capped", "n_obs"]]
          .round(1).to_string())


if __name__ == "__main__":
    main(sys.argv)
