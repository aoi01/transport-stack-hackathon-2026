"""問題4: フィーダー路線網・台数・時刻表・充電計画・カバー率・制約の確認を作る（python -m tsh.p4_report で書き出す）。

材料は tsh.p4_data（人口・使ってよい道・既存の路線・駅の需要）と tsh.p4_stations（駅の表）。
方法の組み合わせは Strategy で切り替える（tsh.p4_compare で単純な方法と比べる）。

1. 駅: デリー市内・需要 2 万以上の駅を、不足の度合い gap（または需要だけ）の順に候補にする
2. 路線: 駅ごとに往復（片道 ≤ 7 km）と循環（1 周 ≤ 7 km）の候補を作り、新しくカバーする人の多い順に 3 本まで
   （または人口を見ない放射状の 3 本）。既存の 1 路線と 70% 以上同じ道を通る候補は外す
3. 路線網: 新しくカバーする人 ÷ 最低限の台数 の大きい順に、最低限の運行が 500 台の 60% に収まるまで入れる
   （路線を作れない駅は自然に外れる）
4. 台数: 夕方 18 時（いちばん遅い）で平方根の法則（または均等）。時間帯ごとの台数も同じ λ の平方根の法則
5. 時刻表と電池: tsh.p4_schedule で 1 台ずつ計算。駅の端の折り返しで充電、休むバスも充電

路線の利用者 d_r(h) = FEEDER_SHARE × 駅の入場 + 出場(h) × 路線が新しくカバーする人 / 駅の 3.5 km 圏の人口。
1 周の時間: 往復 = 2 × (片道 / v_s(h) + 折り返し 5 分)、循環 = 1 周 / v_s(h) + 5 分。
"""
from __future__ import annotations

from dataclasses import dataclass

import networkx as nx
import numpy as np
import pandas as pd
from scipy.spatial import cKDTree

from . import common as C
from . import p4_data as DATA
from . import p4_fleet as F
from . import p4_optimality as OPT
from . import p4_routes as R
from . import p4_schedule as S
from . import p4_speed as V
from . import p4_stations as ST

RESULTS = C.RESULTS / "p4"
FLEET = 500
FEEDER_SHARE = 0.15
PEAK_HOUR = 18
BANDS = {"early 6-8": (6, 8), "am peak 8-11": (8, 11), "midday 11-16": (11, 16),
         "pm peak 16-20": (16, 20), "evening 20-22": (20, 22)}
CATCHMENT_M = 3500
N_TARGETS = 40
LOOP_TARGETS = 12
TARGET_SPACING_M = 700
MAX_COPY = 0.7      # どの 1 本の既存路線とも、道のりの 70% 以上は同じ道を通らない
BASE_SHARE = 0.6    # 最低限の運行（20 分間隔）に使う台数の上限（残りは利用者の多い路線の本数を増やすのに）
LAYOVER_MIN = 5.0
RADIAL_SECTORS = 6


@dataclass(frozen=True)
class Strategy:
    name: str = "ours"
    station_rule: str = "gap"          # gap: 需要 / (1 + 既存の便)、demand: 需要だけ
    target_rule: str = "coverage"      # coverage: 新しくカバーする人、radial: 人口を見ない放射状
    fleet_rule: str = "sqrt"           # sqrt: 平方根の法則、equal: 均等
    loops: bool = True
    n_stations: int | None = None      # None なら候補の駅すべて（路線網の段で台数に入るものが残る）
    stations: tuple[str, ...] = ()     # 駅名で指定する（要項「どの駅の組でも動くこと」）。空なら候補から選ぶ
    select: str = "ilp"                # ilp: 全候補から整数計画で選ぶ、greedy: 駅ごとに 3 本へ絞ってから比の貪欲法


@dataclass
class Context:
    pop: pd.DataFrame
    g: nx.Graph
    xy: dict
    node_ids: np.ndarray
    tree: cKDTree
    links: pd.DataFrame
    city: pd.Series
    stations: pd.DataFrame
    demand_h: pd.DataFrame


def load_context() -> Context:
    pop = DATA.load_population()
    g, xy = DATA.road_graph()
    node_ids = np.array(list(xy))
    tree = cKDTree(np.array([xy[n] for n in node_ids]))
    links = V.load_links()
    t = pd.read_parquet(ST.OUT / "station_table.parquet")
    t = t[t.in_delhi & (t.demand >= ST.MIN_DEMAND)].copy()
    t["gap"] = t.demand / (1.0 + t.bus_departures)
    return Context(pop, g, xy, node_ids, tree, links, V.city_speed(links), t,
                   DATA.hourly_demand(t.stop_id.tolist()))


def candidate_stations(ctx: Context, s: Strategy) -> pd.DataFrame:
    if s.stations:
        missing = set(s.stations) - set(ctx.stations.stop_name)
        if missing:
            raise ValueError(f"候補（デリー市内・需要 {ST.MIN_DEMAND:,} 以上）に無い駅: {sorted(missing)}")
        return ctx.stations[ctx.stations.stop_name.isin(s.stations)]
    key = "gap" if s.station_rule == "gap" else "demand"
    t = ctx.stations.sort_values(key, ascending=False)
    return t.head(s.n_stations) if s.n_stations else t


def _coverage_targets(ctx: Context, cand: list, lp: pd.DataFrame) -> list:
    """既存のバス停から遠く、人の多いところの近くの交差点（互いに 700 m 以上離す）。"""
    cxy = np.array([ctx.xy[n] for n in cand])
    un = lp[~lp.served]
    if un.empty:
        return []
    ut = cKDTree(np.c_[un.x, un.y])
    w = un["pop"].to_numpy()
    score = np.array([w[ix].sum() for ix in ut.query_ball_point(cxy, r=R.WALK_M)])
    picked: list[int] = []
    for k in np.argsort(-score):
        if score[k] <= 0 or len(picked) >= N_TARGETS:
            break
        if all(np.hypot(*(cxy[k] - cxy[j])) >= TARGET_SPACING_M for j in picked):
            picked.append(k)
    return [cand[k] for k in picked]


def _radial_targets(ctx: Context, dist: dict, sx: float, sy: float) -> list:
    """比較用: 人口を見ず、駅のまわりを 6 方向に分けて、それぞれで道のりが最も長い交差点。"""
    best: dict[int, tuple[float, object]] = {}
    for n, d in dist.items():
        if d < R.MIN_M:
            continue
        x, y = ctx.xy[n]
        sec = int((np.degrees(np.arctan2(y - sy, x - sx)) + 360) % 360 // (360 / RADIAL_SECTORS))
        if sec not in best or d > best[sec][0]:
            best[sec] = (d, n)
    return [n for _, n in sorted(best.values(), key=lambda t: -t[0])]


def _route_info(ctx: Context, nodes: list, kind: str, lp: pd.DataFrame) -> dict | None:
    g = ctx.g
    pairs = list(zip(nodes[:-1], nodes[1:], strict=True))
    lengths = np.array([g[a][b]["length"] for a, b in pairs])
    cp = R.copy_share(lengths, [g[a][b]["routes"] for a, b in pairs])
    if cp > MAX_COPY or lengths.sum() > R.MAX_M + 1e-6:
        return None
    pts = np.array([ctx.xy[n] for n in nodes])
    stops = R.stops_along(pts)
    return {"kind": kind, "nodes": nodes, "length_m": float(lengths.sum()), "copy": cp,
            "overlap": R.overlap_share(lengths, np.array([g[a][b]["bus"] for a, b in pairs])),
            "stops": stops, "line": pts, "mask": R.covered(lp, stops)}


def plan_station(ctx: Context, st, s: Strategy, keep_candidates: bool = False) -> dict:
    """1 駅: 出発点、候補の路線（往復・循環）、選んだ路線。
    keep_candidates=True なら、選ぶ前の候補すべて（種類・長さ・カバーする人口のマスの全体での番号）と、
    駅ごとの貪欲法で選んだ候補の番号も返す（tsh.p4_optimality で最適解と比べるため）。"""
    sx, sy = DATA.to_utm([st.stop_lon], [st.stop_lat])[0]
    d, i = ctx.tree.query([sx, sy], k=1)
    out = {"station": st.stop_name, "stop_id": int(st.stop_id), "routes": []}
    if d > R.START_RADIUS_M:
        out["reason"] = f"使ってよい道が {R.START_RADIUS_M} m 以内に無い（最寄り {d:.0f} m）"
        return out
    origin = ctx.node_ids[i]
    near = (np.hypot(ctx.pop.x - sx, ctx.pop.y - sy) <= R.MAX_M + R.WALK_M).to_numpy()
    gidx = np.flatnonzero(near)                     # 駅のまわりの人口のマスの、全体での番号
    lp = ctx.pop[near].reset_index(drop=True)
    catchment = float(lp["pop"][np.hypot(lp.x - sx, lp.y - sy) <= CATCHMENT_M].sum())
    dist = nx.single_source_dijkstra_path_length(ctx.g, origin, cutoff=R.MAX_M, weight="length")
    cand = [n for n, dd in dist.items() if dd >= R.MIN_M]
    if not cand:
        out["reason"] = f"使ってよい道で {R.MIN_M} m 以上先に行けない"
        return out
    radial = s.target_rule == "radial"
    targets = _radial_targets(ctx, dist, sx, sy) if radial else _coverage_targets(ctx, cand, lp)
    infos = [x for p in R.candidate_paths(ctx.g, origin, targets=targets)
             if (x := _route_info(ctx, p, "out-and-back", lp))]
    if s.loops and not radial:
        infos += [x for p in R.candidate_loops(ctx.g, origin, targets[:LOOP_TARGETS])
                  if (x := _route_info(ctx, p, "loop", lp))]
    if radial:
        chosen = list(range(min(R.MAX_ROUTES, len(infos))))
    elif s.select == "ilp":            # 駅ごとには絞らず、全候補を路線網の段（整数計画）に渡す
        chosen = list(range(len(infos)))
    else:
        chosen = R.greedy(lp, [x["mask"] for x in infos])
    if keep_candidates:
        out["candidates"] = [{"kind": x["kind"], "length_m": x["length_m"],
                              "gcov": gidx[x["mask"]].astype(np.int32)} for x in infos]
        out["chosen_idx"] = list(chosen)
    done = lp.served.to_numpy().copy()
    w = lp["pop"].to_numpy()
    for c in chosen:
        info = infos[c]
        info.update(new_pop=float(w[info["mask"] & ~done].sum()), pop_reached=float(w[info["mask"]].sum()),
                    catchment_pop=catchment, name=f"{st.stop_name} #{len(out['routes']) + 1}",
                    gcov=gidx[info["mask"]])
        done |= info["mask"]
        out["routes"].append(info)
    if not out["routes"]:
        out["reason"] = "既存の 1 路線をなぞらず、新しく人をカバーできる候補が無い"
    return out


def cycle_minutes(kind: str, length_km: float, speed_kmh: float) -> tuple[float, float]:
    """1 周の (分, km)。往復は片道を 2 回、循環は 1 周を 1 回。折り返しの待ちは駅の端で 5 分（往復は両端）。"""
    if kind == "loop":
        return length_km / speed_kmh * 60 + LAYOVER_MIN, length_km
    return 2 * (length_km / speed_kmh * 60 + LAYOVER_MIN), 2 * length_km


def route_rows(ctx: Context, p: dict, st) -> list[dict]:
    speed = V.local_speed(ctx.links, st.stop_lat, st.stop_lon, fallback=ctx.city)
    rows = []
    for r in p["routes"]:
        share = r["new_pop"] / max(r["catchment_pop"], 1.0)
        for h in range(6, 22):
            cyc, ckm = cycle_minutes(r["kind"], r["length_m"] / 1000, float(speed.loc[h]))
            rows.append({"route": r["name"], "station": st.stop_name, "kind": r["kind"], "hour": h,
                         "length_km": r["length_m"] / 1000, "cycle_min": cyc, "cycle_km": ckm,
                         "demand": FEEDER_SHARE * float(ctx.demand_h.loc[h, st.stop_id]) * share})
    return rows


def _select_network(ctx: Context, plans: list[dict], rows: pd.DataFrame, select: str = "greedy") -> dict[str, float]:
    """路線網全体で、まだカバーされていない人だけを数えながら、新しくカバーする人 ÷ 最低限（20 分間隔）の台数 の
    大きい路線から、最低限の運行が 500 台の BASE_SHARE に収まるまで入れる。返り値: 路線 → 新しくカバーする人。
    （駅ごとに数えると、近い駅の路線が同じ人を二重に数え、重なりの多い路線を選んでしまう）"""
    peak = rows[rows.hour == PEAK_HOUR].set_index("route").cycle_min
    w = ctx.pop["pop"].where(~ctx.pop.served, 0.0).to_numpy()
    cands = [(r["name"], int(np.ceil(peak[r["name"]] / F.MAX_HEADWAY)), r["gcov"], i)
             for i, p in enumerate(plans) for r in p["routes"]]
    budget = int(FLEET * BASE_SHARE)
    if select == "ilp":
        return _select_ilp(cands, w, budget)
    _, gain = F.select_routes_cover([c[:3] for c in cands], w, budget=budget)
    return gain


def _select_ilp(cands: list, w: np.ndarray, budget: int) -> dict[str, float]:
    """予算つき最大被覆の整数計画（tsh.p4_optimality.solve_ilp、HiGHS）で、全候補から 1 駅 3 本以下で選ぶ。
    駅ごとに先に 3 本へ絞ると、人の多い長い路線（台数が多い）ばかり残り、最適の 83% にとどまっていた
    （docs/p4_optimality.md）。返り値の「新しくカバーする人」は、単独でカバーする人の多い順に、まだ数えていない
    人だけを足していく（路線ごとの内訳を出すため。合計は整数計画の目的関数と同じ）。"""
    inst = OPT.Instance(w, [np.asarray(c[2]) for c in cands], np.array([c[1] for c in cands]),
                        np.array([c[3] for c in cands]), budget)
    res = OPT.solve_ilp(inst, time_limit=120.0, mip_rel_gap=1e-4)
    chosen = sorted(res["chosen"], key=lambda r: -float(w[inst.cov[r]].sum()))
    done = np.zeros(len(w), bool)
    gain = {}
    for r in chosen:
        idx = inst.cov[r]
        gain[cands[r][0]] = float(w[idx[~done[idx]]].sum())
        done[idx] = True
    return gain


def _peak_buses(peak: pd.DataFrame, s: Strategy) -> pd.Series:
    if s.fleet_rule == "equal":     # 比較用: どの路線にも同じ台数（√(d C) をそろえる）
        peak = peak.assign(demand=1.0 / peak.cycle_min)
    return F.allocate_buses(peak, fleet=FLEET)


def _schedules(rt: pd.DataFrame, peak: pd.DataFrame, s: Strategy) -> dict:
    """路線ごとに、時間帯ごとの台数（同じ λ の平方根の法則）を決め、1 台ずつ電池を計算した時刻表。"""
    out = {}
    for r in peak.itertuples():
        x = rt[rt.route == r.route]
        bands, dem = [], []
        for name, (h0, h1) in BANDS.items():
            b = x[(x.hour >= h0) & (x.hour < h1)]
            c, d = float(b.cycle_min.max()), float(b.demand.mean())
            # 時間帯の減らし方はどの方法でも同じ（比べるのは路線の間の配り方だけ）
            n = S.band_buses(r.buses, r.demand, r.cycle_min, d, c)
            bands.append(S.Band(name, h0 * 60, h1 * 60, int(n), c))
            dem.append(d)
        out[r.route] = S.schedule_route(float(x.cycle_km.iloc[0]), bands, int(r.buses),
                                        station_charge_min=LAYOVER_MIN, band_demand=dem)
    return out


def build(ctx: Context, s: Strategy = Strategy()) -> dict:
    stations = list(candidate_stations(ctx, s).itertuples())
    plans = [plan_station(ctx, st, s) for st in stations]
    rows = pd.DataFrame([x for p, st in zip(plans, stations, strict=True) for x in route_rows(ctx, p, st)])
    use_ilp = s.select == "ilp" and s.target_rule != "radial"
    gain = _select_network(ctx, plans, rows, "ilp" if use_ilp else "greedy")
    for p in plans:
        dropped = [r["name"] for r in p["routes"] if r["name"] not in gain]
        p["routes"] = sorted([r for r in p["routes"] if r["name"] in gain], key=lambda r: -gain[r["name"]])
        for k, r in enumerate(p["routes"], 1):
            r["new_pop"] = gain[r["name"]]          # 路線網全体で見た、この路線で新しくカバーする人
            r["name"] = f"{p['station']} #{k}"      # 選んだ路線だけで番号を振り直す
        if dropped and not p["routes"] and "reason" not in p:
            p["reason"] = "台数（500 台）に入らなかった（1 台あたりの新しくカバーする人が少ない）"
    # 利用者の見積もりは、路線網で数え直した新しくカバーする人で作り直す
    rt = pd.DataFrame([x for p, st in zip(plans, stations, strict=True) for x in route_rows(ctx, p, st)])
    peak = rt[rt.hour == PEAK_HOUR].reset_index(drop=True)
    peak["buses"] = _peak_buses(peak, s).to_numpy()
    return {"strategy": s, "plans": plans, "rt": rt, "peak": peak, "sched": _schedules(rt, peak, s)}


def metrics(ctx: Context, net: dict) -> dict:
    """カバー率（路線網全体で重ねて数える）と、需要で重みをつけた平均の待ち時間（運行間隔の半分）。"""
    pop = ctx.pop
    cover = np.zeros(len(pop), bool)
    allxy = np.c_[pop.x, pop.y]
    for p in net["plans"]:
        for r in p["routes"]:
            d, _ = cKDTree(r["stops"]).query(allxy, k=1)
            cover |= d <= R.WALK_M
    wsum = wait = 0.0
    for r in net["peak"].itertuples():
        sch = net["sched"][r.route]
        x = net["rt"][net["rt"].route == r.route]
        for b in sch.bands:
            d = float(x[(x.hour >= b.start_min / 60) & (x.hour < b.end_min / 60)].demand.sum())
            wait += d * (b.cycle_min / max(b.buses, 1)) / 2
            wsum += d
    unserved = float(pop["pop"][~pop.served].sum())
    new = float(pop["pop"][cover & ~pop.served].sum())
    return {"strategy": net["strategy"].name, "stations_with_routes": sum(bool(p["routes"]) for p in net["plans"]),
            "routes": int(len(net["peak"])), "loops": int((net["peak"].kind == "loop").sum()),
            "buses_peak": int(net["peak"].buses.sum()),
            "people_within_400m_of_feeder_stop": round(float(pop["pop"][cover].sum())),
            "people_newly_served": round(new), "share_of_unserved_now_served_%": round(new / unserved * 100, 2),
            "mean_wait_min": round(wait / max(wsum, 1e-9), 2),
            "all_range_ok": all(v.ok for v in net["sched"].values()),
            "chargers_total": int(sum(v.chargers for v in net["sched"].values()))}
