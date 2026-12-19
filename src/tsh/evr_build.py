"""既存バス路線の EV 化シミュレータ: 都市 1 つ分のデータを作り、アプリ（docs/evr）が読む data/<都市>.js に書く。

  PYTHONPATH=src python -m tsh.evr_build <都市の設定> [--fetch] [--offline] [--out docs/evr/data]

    <都市の設定>  src/tsh/evr_cities/<名前>.json の <名前>、または json のパス
    --fetch       OSM の道路（Overpass）を取ってから作る。標高タイルは作るときに要る分だけ取る
    --offline     ネットに出ない（保存済みの OSM・標高タイルだけを使う。無いものは「未取得」として進む）

入力（設定の json に書く。パスはリポジトリの根からの相対）:
  gtfs        GTFS / GTFS-JP の zip
  cache       OSM と標高タイルの保存先（data/ の下。コミットしない）
  depots      営業所の名前と位置。trips.txt の jp_office_id（office_jp.txt）や系統との対応もここに書ける
出力:
  docs/evr/data/<名前>.js      window.EVR_DATA["<名前>"] = {...}（アプリが読む）
  results/evr/<名前>_*.csv     系統・経路パターン・車ごとの 1 日の表（確認用）

計算の中身は各モジュールの説明を参照: evr_gtfs（時刻表）、evr_osm（道路）、evr_match（道幅・高さ制限）、
evr_dem（標高）、evr_blocks（車の 1 日の動きの見積もり）。電池残量や充電の計算はアプリ側（docs/evr/sim.js）で行う。
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import math
import sys
from pathlib import Path

import numpy as np
import pandas as pd

from . import evr_blocks as B
from . import evr_dem as DEM
from . import evr_gtfs as G
from . import evr_match as M
from . import evr_osm as O
from .evr_geo import Proj, cumlen, encode_polyline, resample, simplify

ROOT = Path(__file__).resolve().parents[2]
CITIES = Path(__file__).resolve().parent / "evr_cities"
DAY_KEYS = ("weekday", "saturday", "holiday")
DAYS_PER_YEAR = {"weekday": 245, "saturday": 52, "holiday": 68}      # 年 365 日の内訳の見込み（祝日は休日に入れる）
DETOUR = 1.35               # 道の網が使えないとき: 直線距離 → 道のりの倍率
PROFILE_STEP = 100.0        # アプリに渡す標高の列の間隔（m）


def load_config(name: str) -> dict:
    p = Path(name)
    if not p.exists():
        p = CITIES / f"{name}.json"
    cfg = json.loads(p.read_text(encoding="utf-8"))
    cfg.setdefault("key", p.stem)
    return cfg


def _path(cfg: dict, key: str) -> Path:
    p = Path(cfg[key])
    return p if p.is_absolute() else ROOT / p


def norm_route(name) -> str:
    """系統の名前をそろえる（全角 → 半角、前後の空白、末尾の「系統」、数字の頭の 0 を取る）。"""
    import re
    import unicodedata
    s = unicodedata.normalize("NFKC", str(name)).strip()
    s = re.sub(r"系統$", "", s).strip()
    return re.sub(r"^0+(?=\d)", "", s)


def resolve_depots(cfg: dict, stops: pd.DataFrame) -> list[dict]:
    """営業所の位置。設定に lat・lon があればそれ、無ければ "stop"（最寄りの停留所の名前）の停留所の位置の平均。"""
    out = []
    for d in cfg.get("depots", []):
        d = dict(d)
        if "lat" not in d or "lon" not in d:
            m = stops[(stops["name"] == d.get("stop", "")) & stops["lon"].notna()]
            if not len(m):
                raise ValueError(f"営業所「{d['name']}」の位置が決められない: 停留所「{d.get('stop', '')}」が GTFS に無い")
            d["lat"], d["lon"] = round(float(m["lat"].mean()), 6), round(float(m["lon"].mean()), 6)
            d["note"] = (d.get("note", "") + f" 位置は停留所「{d['stop']}」").strip()
        out.append(d)
    return out


# ---------------------------------------------------------------- 営業所の割り当て

def assign_depots(trips: pd.DataFrame, groups: pd.DataFrame, feed: G.Feed, cfg: dict,
                  term_xy: np.ndarray, depot_xy: np.ndarray) -> tuple[np.ndarray, str]:
    """便ごとの営業所の番号（分からなければ −1）と、決め方の説明。

    1. trips.txt の jp_office_id と office_jp.txt の営業所名が、設定の営業所の名前（または offices の別名）に合えばそれ
    2. 設定の route_depots（系統 → 営業所）があればそれ
    3. どちらも無い系統は、その系統の便の始発・終着のうち近い方までの直線距離の合計がいちばん小さい営業所"""
    depots = cfg.get("depots", [])
    out = np.full(len(trips), -1, int)
    if not depots:
        return out, "営業所の設定なし（出庫・入庫の回送は数えていない）"
    how = []
    names = [d["name"] for d in depots]
    office = feed.get("office_jp")
    if office is not None and (trips["office_id"] != "").mean() > 0.5:
        m = {}
        for r in office.itertuples():
            nm = getattr(r, "office_name", "")
            for i, d in enumerate(depots):
                keys = [d["name"], *d.get("offices", [])]
                if any(k and (k in nm or nm in k) for k in keys):
                    m[r.office_id] = i
        hit = trips["office_id"].map(m)
        out = np.where(hit.notna(), hit.fillna(-1).astype(int), out)
        how.append(f"GTFS-JP の営業所（jp_office_id）で {int((out >= 0).sum()):,} 便")
    d_from = np.hypot(term_xy[trips["t_from"].to_numpy(), 0][:, None] - depot_xy[None, :, 0],
                      term_xy[trips["t_from"].to_numpy(), 1][:, None] - depot_xy[None, :, 1])
    d_to = np.hypot(term_xy[trips["t_to"].to_numpy(), 0][:, None] - depot_xy[None, :, 0],
                    term_xy[trips["t_to"].to_numpy(), 1][:, None] - depot_xy[None, :, 1])
    near = np.minimum(d_from, d_to)
    name_of = {r: norm_route(n) for r, n in zip(groups["route_id"], groups["name"])}
    rd = {norm_route(k): ([v] if isinstance(v, str) else list(v)) for k, v in cfg.get("route_depots", {}).items()}
    if rd:
        idx = {n: i for i, n in enumerate(names)}
        before = int((out >= 0).sum())
        rname = trips["route_id"].map(name_of).to_numpy()
        for k in np.flatnonzero(out < 0):
            cand = [idx[n] for n in rd.get(rname[k], []) if n in idx]
            if cand:
                # 2 つの営業所が受け持つ系統は、その便の始発・終着に近い方の営業所にする（どの便がどちらかは公表されていない）
                out[k] = min(cand, key=lambda i: near[k, i])
        how.append(f"系統ごとの所管営業所の表で {int((out >= 0).sum()) - before:,} 便")
    rest = out < 0
    if rest.any():
        grp = trips["route_id"].map(dict(zip(groups["route_id"], groups["group"]))).to_numpy()
        for g in pd.unique(grp[rest]):
            m = (grp == g)
            best = int(np.argmin(near[m].sum(axis=0)))
            out[m & rest] = best
        how.append(f"系統の終点にいちばん近い営業所で {int(rest.sum()):,} 便（見積もり）")
    return out, "、".join(how)


# ---------------------------------------------------------------- 本体

def build(cfg: dict, fetch: bool = False, online: bool = True, out_dir: Path | None = None,
          results_dir: Path | None = None, log=print) -> dict:
    key = cfg["key"]
    out_dir = out_dir or ROOT / "docs" / "evr" / "data"
    results_dir = results_dir or ROOT / "results" / "evr"
    cache = _path(cfg, "cache") if cfg.get("cache") else None
    P = B.Params(**cfg.get("block_params", {}))

    # ---- 時刻表
    feed = G.read_feed(_path(cfg, "gtfs"))
    days = G.service_days(feed, start=dt.date.fromisoformat(cfg["service_from"]) if cfg.get("service_from") else None)
    groups = G.route_groups(feed, cfg.get("group_by", "auto"))
    parts = []
    for dk in DAY_KEYS:
        if dk in days:
            t = G.day_trips(feed, days[dk]["services"])
            t["day"] = dk
            parts.append(t)
    all_trips = pd.concat(parts, ignore_index=True)
    all_trips, pats = G.add_patterns(all_trips)
    log(f"便: " + "、".join(f"{dk} {int((all_trips['day'] == dk).sum()):,}" for dk in DAY_KEYS if dk in days)
        + f"。経路パターン {len(pats):,}、系統 {groups['group'].nunique():,}")

    stops = G.stop_table(feed)
    depots = resolve_depots(cfg, stops)
    cfg = {**cfg, "depots": depots}
    ok = stops["lon"].notna() & stops["lat"].notna()
    proj = Proj(float(stops.loc[ok, "lon"].mean()), float(stops.loc[ok, "lat"].mean()))
    lines = G.pattern_lines(pats, feed, proj)
    pats["km"] = [ln["km"] for ln in lines]
    pats["source"] = [ln["source"] for ln in lines]
    all_trips["km"] = all_trips["pattern"].map(pats.set_index("pattern")["km"])

    # ---- 終点（始発・終着の停留所のまとまり）
    wk = all_trips[all_trips["day"] == "weekday"].copy()
    ends = pd.concat([wk["first_stop"], wk["last_stop"], all_trips["first_stop"], all_trips["last_stop"]])
    use = pd.concat([wk["first_stop"], wk["last_stop"]]).value_counts()
    ids = [s for s in pd.unique(ends) if s in stops.index and not math.isnan(stops.at[s, "lon"])]
    ex, ey = proj.xy(stops.loc[ids, "lon"].to_numpy(), stops.loc[ids, "lat"].to_numpy())
    term_of, terms = B.cluster_terminals(ids, ex, ey, np.array([float(use.get(s, 0)) for s in ids]),
                                         [stops.at[s, "name"] for s in ids], cfg.get("terminal_link_m", 200.0))
    for t in (all_trips, wk):
        t["t_from"] = t["first_stop"].map(term_of)
        t["t_to"] = t["last_stop"].map(term_of)
    wk = wk.dropna(subset=["t_from", "t_to"]).astype({"t_from": int, "t_to": int})
    pat_from = pats["first_stop"].map(term_of).fillna(-1).astype(int).to_numpy()
    pat_to = pats["last_stop"].map(term_of).fillna(-1).astype(int).to_numpy()
    term_xy = terms[["x", "y"]].to_numpy()
    log(f"終点 {len(terms):,} か所")

    # ---- 道路（OSM）
    ways, osm_meta = [], None
    if cache is not None:
        osm_dir = cache / "osm"
        if fetch and online:
            lon_all, lat_all = stops.loc[ok, "lon"], stops.loc[ok, "lat"]
            box = (float(lat_all.min()) - 0.01, float(lon_all.min()) - 0.012, float(lat_all.max()) + 0.01,
                   float(lon_all.max()) + 0.012)
            if depots:
                box = (min(box[0], min(d["lat"] for d in depots) - 0.01), min(box[1], min(d["lon"] for d in depots) - 0.012),
                       max(box[2], max(d["lat"] for d in depots) + 0.01), max(box[3], max(d["lon"] for d in depots) + 0.012))
            O.fetch(osm_dir, *box)
        if osm_dir.exists():
            ways = O.load_ways(osm_dir)
            mp = osm_dir / "meta.json"
            osm_meta = json.loads(mp.read_text(encoding="utf-8")) if mp.exists() else None
    roads = O.Roads(ways, proj)
    log(f"OSM の道路 {len(roads):,} 本" + ("" if ways else "（未取得。道幅・高さ制限の確認は出ない）"))

    # ---- 経路パターンごとの道の条件と標高
    dem = DEM.Dem(cache / "dem", online=online) if cache is not None else None
    step = M.STEP
    recs = []
    for k, (p, ln) in enumerate(zip(pats.itertuples(), lines)):
        m = M.match_line(ln["x"], ln["y"], roads, step=step)
        c = M.checks(m, roads, step=step) if len(roads) else {
            "matched": 0.0, "narrow": [], "unknown_km": 0.0, "oneway_km": 0.0, "height": [], "weight": [],
            "motor_km": 0.0, "motor_over60_km": 0.0, "structure": np.zeros(len(m["s"]), bool)}
        up = down = grade = 0.0
        prof: list[int] = []
        if dem is not None:
            lon, lat = proj.ll(m["x"], m["y"])
            z_raw = dem.sample(lon, lat)
            if np.isfinite(z_raw).any():
                z = DEM.profile(z_raw, c["structure"], step)
                up, down = DEM.climb(z)
                grade = DEM.max_grade(z, step)
                kk = max(1, int(round(PROFILE_STEP / step)))
                prof = [int(round(v)) for v in z[::kk]]
        # 地図に描く線（5 m の許容で単純化して符号化）
        keep = simplify(ln["x"], ln["y"], 5.0)
        lon_s, lat_s = proj.ll(ln["x"][keep], ln["y"][keep])
        c.pop("structure")
        recs.append({**c, "up": round(up), "down": round(down), "grade": round(grade * 100, 1), "profile": prof,
                     "line": encode_polyline(lat_s, lon_s)})
        if (k + 1) % 200 == 0:
            log(f"  経路 {k + 1:,}/{len(pats):,}")
    if dem is not None:
        log(f"標高: {dem.stats}")

    # ---- 営業所と回送の道のり
    depot_xy = np.array([proj.xy(d["lon"], d["lat"]) for d in depots], float).reshape(-1, 2)
    wk["depot"], depot_how = assign_depots(wk, groups, feed, cfg, term_xy, depot_xy)
    straight = lambda a, b: np.hypot(a[:, 0][:, None] - b[None, :, 0], a[:, 1][:, None] - b[None, :, 1]) * DETOUR / 1000  # noqa: E731
    term_km = straight(term_xy, term_xy)
    d_out = straight(depot_xy, term_xy) if len(depots) else np.zeros((0, len(terms)))
    d_in = d_out.copy()
    dist_how = f"直線距離 × {DETOUR}"
    if ways:
        gr = O.Graph(ways, proj)
        tx, ty = term_xy[:, 0], term_xy[:, 1]
        net = gr.distances((tx, ty), (tx, ty), limit=25_000.0) / 1000
        term_km = np.where(np.isfinite(net) & (net < term_km * 3 + 1.0), net, term_km)
        np.fill_diagonal(term_km, 0.0)
        if len(depots):
            o = gr.distances((depot_xy[:, 0], depot_xy[:, 1]), (tx, ty)) / 1000
            i = gr.distances((tx, ty), (depot_xy[:, 0], depot_xy[:, 1])).T / 1000
            d_out = np.where(np.isfinite(o) & (o < d_out * 3 + 1.0), o, d_out)
            d_in = np.where(np.isfinite(i) & (i < d_in * 3 + 1.0), i, d_in)
        dist_how = f"OSM の道の網の最短の道のり（届かない組は直線距離 × {DETOUR}）"

    # ---- 車ごとの 1 日（仕業の見積もり）
    use_block_ids = (wk["block_id"] != "").mean() > 0.9
    blocks = []
    for d in sorted(wk["depot"].unique()):
        sub = wk[wk["depot"] == d]
        o = d_out[d] if d >= 0 else None
        i = d_in[d] if d >= 0 else None
        seqs = B.chain_from_block_ids(sub, o, i, P) if use_block_ids else B.chain(sub, term_km, o, i, P)
        for seq in seqs:
            blocks.append({"depot": int(d), "legs": B.legs(seq, sub, term_km, o, i, P)})
    summ = B.summarize([b["legs"] for b in blocks])
    summ["depot"] = [b["depot"] for b in blocks]
    log(f"車の 1 日（{'GTFS の block_id' if use_block_ids else '見積もり'}）: {len(blocks):,} 台、"
        f"1 台あたり {summ['km'].mean():.0f} km（中央値 {summ['km'].median():.0f}、最大 {summ['km'].max():.0f}）、"
        f"回送の割合 {summ['deadhead_km'].sum() / max(summ['km'].sum(), 1e-9):.1%}")

    # ---- まとめて書く
    gname = groups.set_index("route_id")
    pats["group"] = pats["route_id"].map(gname["group"])
    order = []
    for g, sub in pats.groupby("group", sort=False):
        order.append((g, gname.loc[sub["route_id"].iloc[0], "name"]))

    def natural(s: str):
        import re
        return [int(x) if x.isdigit() else x for x in re.split(r"(\d+)", str(s))]
    order.sort(key=lambda t: natural(t[1]))
    ridx = {g: i for i, (g, _) in enumerate(order)}
    n_by_day = {dk: all_trips[all_trips["day"] == dk].groupby("pattern").size() for dk in DAY_KEYS}
    official = {}
    if cfg.get("route_stats_csv"):
        rs = pd.read_csv(_path(cfg, "route_stats_csv"), dtype=str)
        official = {norm_route(r.route_no): r for r in rs.itertuples()}

    # 停留所（経路に出てくるものだけ）
    used = pd.unique(np.concatenate([np.array(s, dtype=object) for s in pats["stops"]])) if len(pats) else []
    used = [s for s in used if s in stops.index and not math.isnan(stops.at[s, "lon"])]
    sidx = {s: i for i, s in enumerate(used)}
    out_stops = [[round(float(stops.at[s, "lat"]), 5), round(float(stops.at[s, "lon"]), 5), stops.at[s, "name"]] for s in used]

    routes = [{"name": nm, "long": "", "pat": [], "trips": [0, 0, 0], "km": [0.0, 0.0, 0.0]} for _, nm in order]
    out_pats = []
    for p, rec in zip(pats.itertuples(), recs):
        r = ridx[p.group]
        n = [int(n_by_day[dk].get(p.pattern, 0)) for dk in DAY_KEYS]
        routes[r]["pat"].append(len(out_pats))
        for j in range(3):
            routes[r]["trips"][j] += n[j]
            routes[r]["km"][j] = round(routes[r]["km"][j] + n[j] * p.km, 1)
        if not routes[r]["long"]:
            routes[r]["long"] = gname.loc[p.route_id, "long_name"]
        out_pats.append({"r": r, "h": p.headsign, "a": int(pat_from[p.Index]), "b": int(pat_to[p.Index]),
                         "km": round(p.km, 2), "run": round(p.run_min, 1), "n": n, "ns": int(p.n_stops),
                         "src": p.source, "up": rec["up"], "dn": rec["down"], "gr": rec["grade"],
                         "m": round(rec["matched"], 3), "nw": rec["narrow"], "uk": rec["unknown_km"],
                         "ow": rec["oneway_km"], "ht": rec["height"], "wt": rec["weight"],
                         "mk": rec["motor_km"], "mo": rec["motor_over60_km"],
                         "line": rec["line"], "prof": rec["profile"], "st": [sidx[s] for s in p.stops if s in sidx]})
    wk_depot = wk.assign(group=wk["route_id"].map(gname["group"])).groupby("group")["depot"].agg(lambda s: int(s.mode().iloc[0]))
    for (g, nm), r in zip(order, routes):
        r["depot"] = int(wk_depot.get(g, -1))
        o = official.get(norm_route(nm))
        if o is not None:
            r["official"] = {"section": o.section, "riders_day": float(o.riders_day), "revenue_kyen": float(o.revenue_kyen),
                             "cost_kyen": float(o.cost_kyen), "coeff": float(o.operating_coeff)}

    t_lon, t_lat = proj.ll(terms["x"].to_numpy(), terms["y"].to_numpy())
    out_blocks = [{"d": b["depot"], "l": [[lg[0], round(lg[1], 1), round(lg[2], 1), round(lg[3], 2), lg[4], lg[5], lg[6]]
                                          for lg in b["legs"]]} for b in blocks]
    pois = {"chargers": [], "substations": [], "bus_stations": [], "depots": []}
    if cache is not None and (cache / "osm").exists():
        for q in O.load_pois(cache / "osm"):
            t = q["t"]
            row = [round(q["lat"], 5), round(q["lon"], 5), t.get("name", "")]
            if t.get("amenity") == "charging_station":
                pois["chargers"].append(row + [t.get("operator", ""), t.get("socket:chademo:output", t.get("capacity", ""))])
            elif t.get("power") == "substation":
                pois["substations"].append(row + [t.get("voltage", ""), t.get("operator", "")])
            elif t.get("amenity") == "bus_station":
                pois["bus_stations"].append(row)
            else:
                pois["depots"].append(row + [t.get("landuse", ""), t.get("operator", "")])

    day_info = {}
    for dk in DAY_KEYS:
        if dk in days:
            sub = all_trips[all_trips["day"] == dk]
            day_info[dk] = {**days[dk], "trips": int(len(sub)), "km": round(float(sub["km"].sum()), 0)}
    wkm = day_info["weekday"]["km"]
    annual_km = sum(day_info.get(dk, day_info["weekday"])["km"] * n for dk, n in DAYS_PER_YEAR.items())
    data = {
        "key": key, "city": cfg.get("city", key), "operator": cfg.get("operator", ""),
        "generated": dt.date.today().isoformat(),
        "feed": G.describe(feed), "days": day_info, "days_per_year": DAYS_PER_YEAR,
        "annual_factor": round(annual_km / max(wkm, 1e-9), 1),
        "center": [round(proj.lat0, 5), round(proj.lon0, 5)],
        "depots": [{"name": d["name"], "lat": d["lat"], "lon": d["lon"], "note": d.get("note", "")} for d in depots],
        "terminals": [{"name": r.name, "lat": round(float(la), 5), "lon": round(float(lo), 5)}
                      for r, la, lo in zip(terms.itertuples(), t_lat, t_lon)],
        "stops": out_stops, "routes": routes, "patterns": out_pats, "blocks": out_blocks, "pois": pois,
        "method": {"blocks": "GTFS の block_id" if use_block_ids else "時刻表からの見積もり（実際の仕業ではない）",
                   "block_params": P.__dict__, "depot_assign": depot_how, "deadhead_distance": dist_how,
                   "osm": osm_meta, "dem": (dem.stats if dem is not None else None),
                   "shape_sources": pats["source"].value_counts().to_dict(),
                   "matched_share": round(float(np.average([r["matched"] for r in recs], weights=np.maximum(pats["km"], 1e-9))), 3)
                   if recs else 0.0},
        "official": cfg.get("official", {}), "sources": cfg.get("sources", []), "notice": cfg.get("notice", ""),
    }
    out_dir.mkdir(parents=True, exist_ok=True)
    js = out_dir / f"{key}.js"
    js.write_text("window.EVR_DATA = window.EVR_DATA || {};\nwindow.EVR_DATA[" + json.dumps(key) + "] = "
                  + json.dumps(data, ensure_ascii=False, separators=(",", ":")) + ";\n", encoding="utf-8")
    log(f"書いた: {js}（{js.stat().st_size / 1e6:.2f} MB）")

    # ---- 確認用の表
    results_dir.mkdir(parents=True, exist_ok=True)
    pd.DataFrame([{"route": r["name"], "trips_weekday": r["trips"][0], "km_weekday": r["km"][0], "km_saturday": r["km"][1],
                   "km_holiday": r["km"][2], "patterns": len(r["pat"]), "depot": depots[r["depot"]]["name"] if r["depot"] >= 0 else ""}
                  for r in routes]).to_csv(results_dir / f"{key}_routes.csv", index=False)
    pd.DataFrame([{"route": routes[p["r"]]["name"], "headsign": p["h"], "km": p["km"], "run_min": p["run"],
                   "trips_weekday": p["n"][0], "climb_m": p["up"], "descent_m": p["dn"], "max_grade_pct": p["gr"],
                   "matched": p["m"], "narrow_runs": len(p["nw"]), "unknown_width_km": p["uk"],
                   "height_limits": ";".join(str(h[0]) for h in p["ht"]), "weight_limits": ";".join(str(h[0]) for h in p["wt"]),
                   "motorroad_km": p["mk"], "shape": p["src"]} for p in out_pats]
                 ).to_csv(results_dir / f"{key}_patterns.csv", index=False)
    summ.assign(depot=[depots[d]["name"] if d >= 0 else "" for d in summ["depot"]]).round(1).to_csv(
        results_dir / f"{key}_blocks.csv", index=False)
    return data


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("city")
    ap.add_argument("--fetch", action="store_true")
    ap.add_argument("--offline", action="store_true")
    ap.add_argument("--out", default=None)
    a = ap.parse_args(argv)
    build(load_config(a.city), fetch=a.fetch, online=not a.offline, out_dir=Path(a.out) if a.out else None)
    return 0


if __name__ == "__main__":
    sys.exit(main())
