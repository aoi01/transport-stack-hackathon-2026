"""問題5（メトロ側）: 駅の入場・出場の数から、区間 × 向き × 時間帯ごとの車内人数と混雑度を推定する。

材料:
  - DMRC の GTFS（data/raw/metro_gtfs、Delhi Transport Stack の公開データ）: 駅、路線、時刻表
  - 駅ごと・1 時間ごとの入場数と出場数（DMRC Hourly Footfall、承認制）
  - 駅 × 駅の月間の人数（DMRC Monthly OD、承認制）

手順:
  1. GTFS の時刻表から路線網を作る。路線 × 向き × 隣の駅の区間ごとに辺を 1 本（乗車時間は便の中央値）。
     乗り換え駅は路線をまたいで同じ stop_id なので、同じ駅の別の路線へ移るときに乗り換えの手間（秒）を足す。
  2. 区間 × 時間帯ごとの本数を、その区間の手前の駅を出た時刻で数える。
  3. 時間帯ごとの駅 × 駅の人数を、月間の駅 × 駅の人数を元の形（種）にして、その時間帯の入場数（行）と
     出場数（列）に合うように反復比例法（IPF）で合わせる。
  4. 駅 × 駅の人数を最短経路（乗車時間 + 乗り換えの手間）に乗せ、区間ごとの人数を足し上げる。
  5. 区間の人数を本数で割って 1 列車あたりの人数にし、定員で割って混み具合にする。

いまの簡略化（技術ノートに書く）:
  - 入場した時間帯のまま、経路のすべての区間に人数を置く（長い移動では次の時間帯にずれる分を無視）。
  - 経路は 1 本だけ（最短）。同じくらい速い経路が複数あるときに分けない。
  - 定員は仮定（ブリーフでは "to be confirmed"）。CAPACITY を参照。
"""
from __future__ import annotations

import json
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import NamedTuple

import numpy as np
import pandas as pd
from scipy.sparse import csr_matrix
from scipy.sparse.csgraph import dijkstra

from . import common as C

METRO_GTFS = C.ROOT / "data/raw/metro_gtfs"
OUT = C.PROCESSED / "metro"

# 乗り換えの手間（秒）。乗り換えの歩きと待ちの目安。2019 年の PHPDT では 300 秒と 900 秒の差は雑音の範囲で
# 決めきれないので、TRANSFER_PENALTY_RANGE_S を不確かさの幅として出す（docs/p5_root_cause_ja.md 2.5）
TRANSFER_PENALTY_S = 300
TRANSFER_PENALTY_RANGE_S = (300, 900)

# 歩いて乗り換える駅の組（GTFS では別の駅 ID）: (駅名 A, 駅名 B, 歩く秒)。公式の乗り換え（歩道橋）だけ。
# 地図上で 800m 以内の別路線の駅は他にもある（ITO と Supreme Court など）が、公式の乗り換えではないので入れない
WALK_LINKS: tuple[tuple[str, str, float], ...] = (
    ("Noida Sec-52", "Noida Sector 51", 300),      # ブルー線 ↔ アクア線（NMRC）、約 300m
    ("Punjabi Bagh", "Punjabi Bagh West", 600),   # グリーン線 ↔ ピンク線、約 670m
)

# GTFS の登録の誤りの補正: route_short_name → 扱う service_id。
# R_RS_R（Shaheed Sthal → Rithala、レッド線の西行き全線）の 59 便だけが saturday で登録され、平日に西行きの便が
# 無くなっていた（土曜の便はこの系統だけ。2026-12-01 確認）。平日の便として扱う
SERVICE_FIXES: dict[str, str] = {"R_RS_R": "weekday"}

# 複数の経路への振り分け（Network.alternatives > 1 のとき）。乗り換えのある移動だけ、最速の経路の区間を
# 通りにくくして（重みを 1 + OVERLAP_PENALTY 倍）別の経路を探し、所要時間のロジットで人数を分ける
OVERLAP_PENALTY = 0.5
LOGIT_THETA_PER_MIN = 0.5    # 1 分遅い経路は e^-0.5 ≈ 0.61 倍選ばれる
MAX_EXTRA_S = 600            # 最速より 10 分を超えて遅い経路は使わない
# 問題5の計算で使う経路の数（ブリーフで「自分たちで決めること」。乗り換えのある移動の約半分が 2 本以上に分かれる）
ALTERNATIVES = 3

# 1 両あたりの定員（人）。幅 3.2 m の車両（座席 50 + 立席、1 m² に 6 人）で約 300 人とする（仮定）
PER_COACH = 300
SEATS_PER_COACH = 50
# 路線ごとの編成の両数（ブリーフでは "to be confirmed"。docs/p5_root_cause_ja.md 2.6 で確かめた値。
# Green は 4 両。以前は 6 両としていた）
COACHES = {
    "BLUE": 8, "YELLOW": 8, "RED": 8, "VIOLET": 6, "PINK": 6, "MAGENTA": 6,
    "GREEN": 4, "GRAY": 4, "ORANGE/AIRPORT": 6, "AQUA": 4, "RAPID": 3,
}
DEFAULT_COACHES = 6
CAPACITY = {line: n * PER_COACH for line, n in COACHES.items()}
# Green 線と Violet 線は幅 2.9 m の車両。BEML の車両資料から 1 m² に 6 人で数えた編成の定員
# （docs/p5_root_cause_ja.md 2.6。1 両 300 人で数えると Green 4 両 1,200 人・Violet 6 両 1,800 人で多すぎる）
CAPACITY.update({"GREEN": 1030, "VIOLET": 1567})


def seats_share(line: str) -> float:
    """定員に対する座席の割合（1 両 50 席）。幅の狭い車両は定員が少ない分だけ割合が大きい。"""
    coaches = COACHES.get(line, DEFAULT_COACHES)
    return SEATS_PER_COACH * coaches / CAPACITY.get(line, coaches * PER_COACH)


# GTFS の駅の座標の誤り（docs/p5_root_cause_ja.md 1 章）。Adarsh Nagar は GTB Nagar の近くに、
# Sarojini Nagar は Bhikaji Cama Place と同じ点に登録されている。Wikipedia の駅の座標で置き換える
STOP_COORD_FIXES: dict[str, tuple[float, float]] = {
    "Adarsh Nagar": (28.716535, 77.170452),
    "Sarojini Nagar": (28.575807, 77.198571),
}

# Green 線の Kirti Nagar 支線の区間（両端の駅名）。本数の表は第三者の転載で、2021 年の表（9 分間隔）と今の表
# （8 分 20 秒）で約 8% 違う。場合分けで本数を GREEN_BRANCH_FREQ_LOW 倍にする（docs/p5_root_cause_ja.md 2.6）
GREEN_BRANCH = (("Kirti Nagar", "Satguru Ram Singh Marg"), ("Satguru Ram Singh Marg", "Ashok Park Main"))
GREEN_BRANCH_FREQ_LOW = 0.92

# 混み具合（1 台・1 列車あたりの人数 ÷ 定員）の段階: 座席の分まで seats、定員まで standing、超えると crowded
SEATS_MAX = 0.5      # バス（座席 35 / 定員 70）
STANDING_MAX = 1.0
LEVELS = ("seats", "standing", "crowded")
# メトロは座席が少ない（1 両約 50 席 / 定員 300）。定員の 1/6 を超えると立つ人が出る
METRO_SEATS_SHARE = 50 / PER_COACH
# 詰め込みの上限（1 両約 400 人 ≈ 8 人/m²）。超える推定は時刻表の本数が少なすぎる区間の見かけの値とみて頭打ちにする
METRO_CRUSH_SHARE = 400 / PER_COACH


def line_name(route_long_name: str) -> str:
    """route_long_name の先頭（'_' の前）が路線名。RED と RAPID は short_name では区別できない。"""
    return str(route_long_name).split("_", 1)[0].strip()


def gtfs_seconds(hhmmss: str) -> int:
    """GTFS の時刻（24 時を超えることがある）を 0 時からの秒にする。"""
    h, m, s = (int(x) for x in str(hhmmss).split(":"))
    return h * 3600 + m * 60 + s


def crowding_level(fullness: float, seats_share: float = SEATS_MAX) -> str:
    """混み具合の段階。seats_share は定員に対する座席の割合（バス 0.5、メトロ METRO_SEATS_SHARE）。"""
    if fullness <= seats_share:
        return LEVELS[0]
    if fullness <= STANDING_MAX:
        return LEVELS[1]
    return LEVELS[2]


def load_gtfs(path: Path = METRO_GTFS) -> dict[str, pd.DataFrame]:
    if not (path / "stop_times.txt").exists():
        raise FileNotFoundError(
            f"{path} に DMRC の GTFS がない。delhi.transportstack.in の "
            "'Delhi Metro: Static Data - DMRC' を落として展開する")
    names = ("stops", "routes", "trips", "stop_times")
    gtfs = {n: pd.read_csv(path / f"{n}.txt") for n in names}
    gtfs["stops"] = fix_stop_coords(gtfs["stops"])
    return gtfs


def fix_stop_coords(stops: pd.DataFrame, fixes: dict[str, tuple[float, float]] | None = None) -> pd.DataFrame:
    """STOP_COORD_FIXES の駅の座標を置き換える（駅名で引く）。"""
    fixes = STOP_COORD_FIXES if fixes is None else fixes
    out = stops.copy()
    for name, (lat, lon) in fixes.items():
        hit = out.stop_name == name
        out.loc[hit, "stop_lat"] = lat
        out.loc[hit, "stop_lon"] = lon
    return out


def segment_length_m(stops: pd.DataFrame, edges: pd.DataFrame) -> pd.Series:
    """区間の両端の駅の直線距離（m）。edges: from_stop, to_stop。"""
    pos = stops.set_index("stop_id")[["stop_lat", "stop_lon"]]
    a = pos.reindex(edges.from_stop.to_numpy())
    b = pos.reindex(edges.to_stop.to_numpy())
    return pd.Series(C.dist_m(a.stop_lat.to_numpy(), a.stop_lon.to_numpy(),
                              b.stop_lat.to_numpy(), b.stop_lon.to_numpy()), index=edges.index)


def scale_frequency(frequency: pd.DataFrame, stops: pd.DataFrame, line: str,
                    pairs: tuple[tuple[str, str], ...], factor: float) -> pd.DataFrame:
    """路線 line の区間（駅名の組、両向き）の本数を factor 倍にする（場合分け用。trains は小数になる）。"""
    by_name = dict(zip(stops.stop_name, stops.stop_id, strict=True))
    keys = set()
    for a, b in pairs:
        if a not in by_name or b not in by_name:
            raise ValueError(f"駅が GTFS に無い: {a}, {b}")
        keys |= {(by_name[a], by_name[b]), (by_name[b], by_name[a])}
    pair = np.array([(f, t) in keys for f, t in zip(frequency.from_stop, frequency.to_stop, strict=True)], dtype=bool)
    hit = (frequency.line == line).to_numpy() & pair
    out = frequency.copy()
    out["trains"] = out.trains.astype(float)
    out.loc[hit, "trains"] *= factor
    return out


def _hops(gtfs: dict[str, pd.DataFrame], service: str,
          service_fixes: dict[str, str] | None = None) -> pd.DataFrame:
    """便ごとの隣り合う駅の組（路線、出発駅、到着駅、出発の秒、乗車時間）。"""
    routes = gtfs["routes"].assign(line=lambda d: d.route_long_name.map(line_name))
    fixes = service_fixes or {}
    trips = gtfs["trips"].merge(routes[["route_id", "route_short_name"]], on="route_id", how="left")
    effective = np.array([fixes.get(r, s) for r, s in zip(trips.route_short_name, trips.service_id, strict=True)],
                         dtype=object)
    trips = trips[effective == service][["trip_id", "route_id"]]
    st = (gtfs["stop_times"][["trip_id", "stop_id", "stop_sequence", "arrival_time", "departure_time"]]
          .merge(trips, on="trip_id")
          .merge(routes[["route_id", "line"]], on="route_id")
          .sort_values(["trip_id", "stop_sequence"]))
    dep = st.departure_time.map(gtfs_seconds).to_numpy()
    arr = st.arrival_time.map(gtfs_seconds).to_numpy()
    same_trip = st.trip_id.to_numpy()[1:] == st.trip_id.to_numpy()[:-1]
    hops = pd.DataFrame({
        "line": st.line.to_numpy()[:-1],
        "from_stop": st.stop_id.to_numpy()[:-1],
        "to_stop": st.stop_id.to_numpy()[1:],
        "dep_s": dep[:-1],
        "run_s": arr[1:] - dep[:-1],
    })[same_trip]
    return hops[hops.from_stop != hops.to_stop].reset_index(drop=True)


def build_edges(gtfs: dict[str, pd.DataFrame], service: str = "weekday",
                service_fixes: dict[str, str] | None = None) -> pd.DataFrame:
    """路線 × 向き × 区間の辺。乗車時間は便の中央値（秒）。"""
    hops = _hops(gtfs, service, service_fixes)
    return (hops.groupby(["line", "from_stop", "to_stop"], as_index=False)
            .agg(run_s=("run_s", "median"), trips=("run_s", "size")))


def segment_frequency(gtfs: dict[str, pd.DataFrame], service: str = "weekday",
                      service_fixes: dict[str, str] | None = None) -> pd.DataFrame:
    """区間 × 時間帯（手前の駅を出た時刻、0〜23 時）ごとの本数。"""
    hops = _hops(gtfs, service, service_fixes).assign(hour=lambda d: (d.dep_s // 3600) % 24)
    return (hops.groupby(["line", "from_stop", "to_stop", "hour"], as_index=False)
            .size().rename(columns={"size": "trains"}))


def ipf(seed: np.ndarray, row_targets: np.ndarray, col_targets: np.ndarray,
        max_iter: int = 200, tol: float = 1e-8) -> np.ndarray:
    """反復比例法。seed の 0 は 0 のまま、行の和を row_targets、列の和を col_targets に合わせる。

    入場と出場の合計が違うとき（時間帯の境目をまたぐ移動など）は、列を入場の合計に合わせて縮める。
    """
    seed = np.asarray(seed, dtype=float)
    rows = np.asarray(row_targets, dtype=float)
    cols = np.asarray(col_targets, dtype=float)
    if seed.ndim != 2 or seed.shape != (rows.size, cols.size):
        raise ValueError(f"形が合わない: seed {seed.shape}, rows {rows.shape}, cols {cols.shape}")
    if (seed < 0).any() or (rows < 0).any() or (cols < 0).any():
        raise ValueError("負の値は扱えない")
    if cols.sum() > 0:
        cols = cols * (rows.sum() / cols.sum())
    x = seed.copy()
    for _ in range(max_iter):
        rs = x.sum(axis=1)
        x *= np.divide(rows, rs, out=np.zeros_like(rs), where=rs > 0)[:, None]
        cs = x.sum(axis=0)
        x *= np.divide(cols, cs, out=np.zeros_like(cs), where=cs > 0)[None, :]
        if np.abs(x.sum(axis=1) - rows).max() <= tol * max(rows.max(), 1.0):
            break
    return x


def logit_shares(costs_s: np.ndarray, theta_per_min: float = LOGIT_THETA_PER_MIN,
                 max_extra_s: float = MAX_EXTRA_S) -> np.ndarray:
    """経路の所要時間（秒）から、それぞれを選ぶ割合。最速より max_extra_s を超えて遅い経路は 0。"""
    c = np.asarray(costs_s, dtype=float)
    extra = c - c.min()
    w = np.where(extra <= max_extra_s, np.exp(-theta_per_min * extra / 60.0), 0.0)
    return w / w.sum()


class Hop(NamedTuple):
    line: str
    from_stop: int
    to_stop: int


@dataclass(frozen=True)
class Network:
    """駅と路線の網。経路は「駅（入口）→ 路線上の駅 → … → 駅（出口）」の状態の網で探す。"""

    edges: pd.DataFrame
    frequency: pd.DataFrame
    stations: list[int]
    transfer_penalty_s: float
    walks: tuple[tuple[int, int, float], ...] = ()   # (駅 ID, 駅 ID, 歩く秒)。両向きに使う
    alternatives: int = 1      # 1 なら最短の 1 本だけ。2 以上で乗り換えのある移動を複数の経路に振り分ける
    _incidence: dict = field(default_factory=dict, repr=False, compare=False)

    @classmethod
    def from_gtfs(cls, gtfs: dict[str, pd.DataFrame], service: str = "weekday",
                  transfer_penalty_s: float = TRANSFER_PENALTY_S,
                  walk_links: tuple[tuple[str, str, float], ...] = (),
                  service_fixes: dict[str, str] | None = None, alternatives: int = 1) -> "Network":
        if alternatives < 1:
            raise ValueError(f"alternatives は 1 以上: {alternatives}")
        edges = build_edges(gtfs, service, service_fixes)
        stations = sorted(set(edges.from_stop) | set(edges.to_stop))
        by_name = dict(zip(gtfs["stops"].stop_name, gtfs["stops"].stop_id, strict=True))
        walks = []
        for a, b, sec in walk_links:
            missing = [x for x in (a, b) if by_name.get(x) not in stations]
            if missing:
                raise ValueError(f"歩いて乗り換える駅が路線網に無い: {missing}")
            walks.append((int(by_name[a]), int(by_name[b]), float(sec)))
        return cls(edges=edges, frequency=segment_frequency(gtfs, service, service_fixes),
                   stations=stations, transfer_penalty_s=transfer_penalty_s, walks=tuple(walks),
                   alternatives=alternatives)

    def _graph(self) -> tuple[csr_matrix, dict, int, int]:
        """状態の網。節点: 駅の入口 n 個、駅の出口 n 個、(駅, 路線) の組。"""
        n = len(self.stations)
        idx = {s: i for i, s in enumerate(self.stations)}
        pairs = sorted(set(zip(self.edges.from_stop, self.edges.line, strict=True))
                       | set(zip(self.edges.to_stop, self.edges.line, strict=True)))
        node = {p: 2 * n + k for k, p in enumerate(pairs)}
        src, dst, w = [], [], []

        def add(a: int, b: int, cost: float) -> None:
            src.append(a)
            dst.append(b)
            # 0 の重みは疎行列で消えるので、ごく小さい値にする
            w.append(max(cost, 1e-6))

        for (s, _line), v in node.items():
            add(idx[s], v, 0)          # 入口 → 乗る
            add(v, n + idx[s], 0)      # 降りる → 出口
        by_station: dict[int, list[int]] = {}
        for (s, _), v in node.items():
            by_station.setdefault(s, []).append(v)
        for vs in by_station.values():
            for a in vs:
                for b in vs:
                    if a != b:
                        add(a, b, self.transfer_penalty_s)
        for a, b, sec in self.walks:
            for x, y in ((a, b), (b, a)):
                for va in by_station.get(x, []):
                    for vb in by_station.get(y, []):
                        add(va, vb, self.transfer_penalty_s + sec)
        for r in self.edges.itertuples(index=False):
            add(node[(r.from_stop, r.line)], node[(r.to_stop, r.line)], float(r.run_s))
        size = 2 * n + len(node)
        g = csr_matrix((w, (src, dst)), shape=(size, size))
        return g, {v: k for k, v in node.items()}, n, size

    @staticmethod
    def _walk_back(pred: np.ndarray, origin: int, dest: int) -> list[int]:
        """先行の節点の表から、origin → dest の節点の並び（届かなければ空）。"""
        nodes, v = [dest], dest
        while v != origin:
            v = pred[v]
            if v < 0:
                return []
            nodes.append(v)
        return nodes[::-1]

    @staticmethod
    def _hops_of(nodes: list[int], rev: dict) -> tuple[list[Hop], int]:
        """節点の並び → 乗車の区間と、乗り換えの回数。同じ路線の別の駅への移動が乗車の区間、
        路線が変わる移動（同じ駅の別の路線、歩く乗り換え）が乗り換え。"""
        hops, transfers = [], 0
        for u, v in zip(nodes[:-1], nodes[1:], strict=True):
            if u in rev and v in rev:
                (su, lu), (sv, lv) = rev[u], rev[v]
                if lu == lv and su != sv:
                    hops.append(Hop(lu, int(su), int(sv)))
                else:
                    transfers += 1
        return hops, transfers

    def _paths(self) -> tuple[csr_matrix, list[Hop]]:
        """駅 × 駅の組 → 通る区間 の対応表（行: 出発 i × n + 到着 j、列: 区間、値: その区間を通る人の割合）。
        あわせて、いちばん多く乗る経路だけの表（path() 用）を _incidence["best"] に持つ。"""
        if "m" in self._incidence:
            return self._incidence["m"], self._incidence["hops"]
        g, rev, n, size = self._graph()
        coo = g.tocoo()
        weight = {(int(a), int(b)): float(w) for a, b, w in zip(coo.row, coo.col, coo.data, strict=True)}
        _, pred = dijkstra(g, directed=True, indices=list(range(n)), return_predecessors=True)
        hops: list[Hop] = []
        hop_id: dict[Hop, int] = {}
        rows, cols, vals, best_rows, best_cols = [], [], [], [], []

        def col(h: Hop) -> int:
            k = hop_id.setdefault(h, len(hops))
            if k == len(hops):
                hops.append(h)
            return k

        def cost(nodes: list[int]) -> float:
            return sum(weight[(u, v)] for u, v in zip(nodes[:-1], nodes[1:], strict=True))

        for i in range(n):
            for j in range(n):
                if i == j:
                    continue
                nodes = self._walk_back(pred[i], i, n + j)
                if not nodes:
                    continue
                first, transfers = self._hops_of(nodes, rev)
                paths = [(nodes, first)]
                if self.alternatives > 1 and transfers > 0:
                    paths += self._alternatives(coo, size, i, n + j, nodes, rev)
                shares = logit_shares(np.array([cost(nd) for nd, _ in paths]))
                r = i * n + j
                for (_, hs), s in zip(paths, shares, strict=True):
                    if s <= 0:
                        continue
                    for h in hs:
                        rows.append(r)
                        cols.append(col(h))
                        vals.append(s)
                for h in paths[int(np.argmax(shares))][1]:
                    best_rows.append(r)
                    best_cols.append(col(h))
        shape = (n * n, len(hops))
        m = csr_matrix((vals, (rows, cols)), shape=shape)
        m.sum_duplicates()
        self._incidence["m"], self._incidence["hops"] = m, hops
        self._incidence["best"] = csr_matrix((np.ones(len(best_rows)), (best_rows, best_cols)), shape=shape)
        return m, hops

    def _alternatives(self, coo, size: int, origin: int, dest: int, nodes: list[int],
                      rev: dict) -> list[tuple[list[int], list[Hop]]]:
        """見つけた経路の区間を通りにくくして、別の経路を alternatives − 1 本まで探す（同じ経路は除く）。"""
        if "edge_pos" not in self._incidence:
            self._incidence["edge_pos"] = {(int(a), int(b)): k
                                           for k, (a, b) in enumerate(zip(coo.row, coo.col, strict=True))}
        edge_pos = self._incidence["edge_pos"]
        found, out = [nodes], []
        w = coo.data.copy()
        for _ in range(self.alternatives - 1):
            for u, v in zip(found[-1][:-1], found[-1][1:], strict=True):
                w[edge_pos[(u, v)]] *= 1 + OVERLAP_PENALTY
            g2 = csr_matrix((w, (coo.row, coo.col)), shape=(size, size))
            _, pr = dijkstra(g2, directed=True, indices=origin, return_predecessors=True)
            alt = self._walk_back(pr, origin, dest)
            if not alt or alt in found:
                continue
            found.append(alt)
            out.append((alt, self._hops_of(alt, rev)[0]))
        return out

    def path(self, origin: int, dest: int) -> list[Hop]:
        """origin から dest への経路（区間の並び）。振り分けているときは、いちばん多く乗る経路。"""
        if origin == dest:
            return []
        self._paths()
        m, hops = self._incidence["best"], self._incidence["hops"]
        n = len(self.stations)
        i, j = self.stations.index(origin), self.stations.index(dest)
        cols = m.getrow(i * n + j).indices
        seq = [hops[c] for c in cols]
        # 区間を乗る順に並べる。残りの区間の到着駅に無い出発駅が、次に乗る区間（歩く乗り換えで駅が飛んでもよい）
        # いまいる駅から続く区間があればそれを先に選ぶ
        rest, out, cur = list(seq), [], origin
        while rest:
            ends = {h.to_stop for h in rest}
            heads = [h for h in rest if h.from_stop not in ends]
            head = next((h for h in heads if h.from_stop == cur), heads[0])
            out.append(head)
            rest.remove(head)
            cur = head.to_stop
        return out

    def assign(self, od: pd.DataFrame) -> pd.DataFrame:
        """駅 × 駅の人数（index: 出発駅、columns: 到着駅）を経路に乗せ、区間ごとの人数にする。"""
        m, hops = self._paths()
        n = len(self.stations)
        mat = od.reindex(index=self.stations, columns=self.stations,
                         fill_value=0).to_numpy(float, copy=True)
        np.fill_diagonal(mat, 0)
        load = m.T @ mat.reshape(n * n)
        seg = pd.DataFrame(hops, columns=["line", "from_stop", "to_stop"]).assign(load=load)
        full = self.edges[["line", "from_stop", "to_stop"]].merge(
            seg, on=["line", "from_stop", "to_stop"], how="left")
        return full.assign(load=full.load.fillna(0.0))


def per_train(seg: pd.DataFrame, frequency: pd.DataFrame,
              capacity: dict[str, float] | None = None) -> pd.DataFrame:
    """区間 × 時間帯の人数（列 hour が必要）を本数で割り、1 列車あたりの人数と混み具合にする。
    詰め込みの上限（定員 × METRO_CRUSH_SHARE）を超える推定は頭打ちにして capped を付ける。"""
    cap = capacity if capacity is not None else CAPACITY
    out = seg.merge(frequency, on=["line", "from_stop", "to_stop", "hour"], how="left")
    trains = out.trains.fillna(0).astype(float)
    raw = np.divide(out.load, trains, out=np.full(len(out), np.nan), where=trains > 0)
    capv = out.line.map(lambda ln: cap.get(ln, DEFAULT_COACHES * PER_COACH)).astype(float)
    crush = capv * METRO_CRUSH_SHARE
    lpt = np.fmin(raw, crush)
    fullness = lpt / capv
    seats = out.line.map(seats_share) if capacity is None else pd.Series(METRO_SEATS_SHARE, index=out.index)
    return out.assign(
        trains=trains, load_per_train=lpt, capacity=capv, fullness=fullness,
        load_raw=raw, capped=np.nan_to_num(raw) > crush,
        level=[crowding_level(f, s) if np.isfinite(f) else None for f, s in zip(fullness, seats, strict=True)])


def network_summary(net: Network, gtfs: dict[str, pd.DataFrame]) -> dict:
    freq = net.frequency
    peak = freq[freq.hour.isin([8, 9, 18, 19])]
    return {
        "stations": len(net.stations),
        "lines": sorted(net.edges.line.unique().tolist()),
        "segments": int(len(net.edges)),
        "weekday_trains_per_hour_median_peak": float(peak.trains.median()) if len(peak) else None,
        "weekday_trains_per_hour_median_all": float(freq.trains.median()),
        "stops_in_gtfs": int(len(gtfs["stops"])),
    }


def main(argv: list[str]) -> None:
    cmd = argv[1] if len(argv) > 1 else "network"
    if cmd != "network":
        raise SystemExit(f"使い方: python -m tsh.metro network（未知のコマンド: {cmd}）")
    gtfs = load_gtfs()
    net = Network.from_gtfs(gtfs, walk_links=WALK_LINKS, service_fixes=SERVICE_FIXES,
                            alternatives=ALTERNATIVES)
    OUT.mkdir(parents=True, exist_ok=True)
    net.edges.to_parquet(OUT / "edges.parquet", index=False)
    net.frequency.to_parquet(OUT / "frequency.parquet", index=False)
    m, _ = net._paths()
    has = m.getnnz(axis=1) > 0
    smallest = np.array([r.data.min() if r.nnz else 1.0 for r in m])
    summary = network_summary(net, gtfs) | {
        "od_pairs_with_path": int(has.sum()), "alternatives": ALTERNATIVES,
        "od_pairs_split_over_paths": int((has & (smallest < 0.999)).sum())}
    (C.RESULTS / "metro_network.json").write_text(json.dumps(summary, indent=1, ensure_ascii=False))
    print(json.dumps(summary, indent=1, ensure_ascii=False))


if __name__ == "__main__":
    main(sys.argv)
