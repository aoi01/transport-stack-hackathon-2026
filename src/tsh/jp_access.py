"""日本版: 「バスが遠い人」を数える（既存のバス停から道のりで 300 m 超。比較用に 400 m、坂を考えた版も）。

1. 歩く道の網（国土数値情報 N13 の道路中心線。徒歩道・石段を含む。OSM の walk でも作れる）を平面直角座標（m）にし、節点ごとの標高を地理院の標高タイルから引く。
2. 既存のバス停（P11 のうちデマンドだけの停留所を除いたもの + GTFS の CC0 フィード）を最寄りの節点に寄せ、
   すべてのバス停から同時に最短距離を求める（scipy の dijkstra、min_only）。
   - 平地版: 辺の重み = 長さ
   - 坂あり版: 辺の重み = 長さ × 平地の速さ / Tobler の歩く速さ（登り・急な下りほど長く数える。「坂を考えた 300 m」）。
     家 → バス停 と バス停 → 家 の遠い方を使う（行きは下りでも帰りは登り）。
     橋・トンネル（N13 の道路状態 2・3、OSM なら bridge / tunnel）は地面の標高が道の高さではないので勾配 0。勾配は ±30% で切る。
3. 250 m メッシュの人口を、メッシュの中の歩く道の節点に均等に配る（節点が無いメッシュは中心に最も近い節点へ）。
4. 節点ごとに距離と人口を持ち、しきい値を超える人を「バスが遠い人」とする。
"""
from __future__ import annotations



import numpy as np
import pandas as pd
from scipy.sparse import csr_matrix
from scipy.sparse.csgraph import dijkstra
from scipy.spatial import cKDTree

from . import jp_data as D

MAX_GRADE = 0.30
LIMIT_M = 3000.0        # これより遠い距離は計算しない（inf のまま。どのしきい値でも「遠い」）


def tobler_kmh(grade: np.ndarray | float) -> np.ndarray | float:
    """Tobler の歩行関数（km/h）。grade = 高さの差 / 水平距離（登りが正）。平地で約 5.0 km/h、−5% の下りで最速 6 km/h。"""
    return 6.0 * np.exp(-3.5 * np.abs(np.asarray(grade) + 0.05))


FLAT_KMH = float(tobler_kmh(0.0))


def slope_factor(grade) -> np.ndarray:
    """坂の道のりの倍率（平地の速さ / その勾配の速さ）。1 より大きいほど「長く感じる」。"""
    g = np.clip(np.asarray(grade, float), -MAX_GRADE, MAX_GRADE)
    return FLAT_KMH / tobler_kmh(g)


class WalkNet:
    """歩く道の網を配列にしたもの。xy は m（CRS_M）、z は標高（m）。辺は向きつき（往復で 2 本）。"""

    def __init__(self, x, y, lon, lat, u, v, length, flat_edge, source: str):
        self.x, self.y, self.lon, self.lat = x, y, lon, lat
        self.u, self.v = u, v
        self.length = np.maximum(length, 0.1)
        self.flat_edge = flat_edge
        self.n = len(x)
        self.source = source
        self.tree = cKDTree(np.c_[self.x, self.y])
        self.z = None
        self.dem_stats = None

    @classmethod
    def from_n13(cls, n13) -> "WalkNet":
        """国土数値情報 N13（電子国土基本図の道路中心線。徒歩道・石段も含む）から作る。線の端を 0.1 m に丸めて
        つなぎ、いちばん大きいつながりだけ残す。橋・高架（状態 2）とトンネル（3）は勾配 0。"""
        import networkx as nx
        from pyproj import Transformer
        g = n13.to_crs(D.CRS_M)
        first = np.array([ls.coords[0][:2] for ls in g.geometry])
        last = np.array([ls.coords[-1][:2] for ls in g.geometry])
        ln = g.geometry.length.to_numpy()
        keys = np.round(np.r_[first, last], 1)
        uniq, inv = np.unique(keys, axis=0, return_inverse=True)
        inv = inv.ravel()
        a, b = inv[: len(g)], inv[len(g):]
        G = nx.Graph()
        G.add_edges_from(zip(a, b, strict=True))
        big = max(nx.connected_components(G), key=len)
        keep_node = np.zeros(len(uniq), bool)
        keep_node[list(big)] = True
        ke = keep_node[a] & keep_node[b] & (a != b)
        new = np.full(len(uniq), -1)
        new[keep_node] = np.arange(keep_node.sum())
        xy = uniq[keep_node]
        lon, lat = Transformer.from_crs(D.CRS_M, D.CRS_LL, always_xy=True).transform(xy[:, 0], xy[:, 1])
        flat = g["N13_004"].astype(str).isin(["2", "3"]).to_numpy()[ke]
        u, v, l = new[a[ke]], new[b[ke]], ln[ke]
        return cls(xy[:, 0], xy[:, 1], np.asarray(lon), np.asarray(lat), np.r_[u, v], np.r_[v, u], np.r_[l, l],
                   np.r_[flat, flat], "N13")

    @classmethod
    def from_osm(cls, G) -> "WalkNet":
        import osmnx as ox
        Gp = ox.project_graph(G, to_crs=D.CRS_M)
        nodes = list(Gp.nodes)
        pos = {n: i for i, n in enumerate(nodes)}
        u, v, ln, flat = [], [], [], []
        for a, b, d in Gp.edges(data=True):
            u.append(pos[a])
            v.append(pos[b])
            ln.append(float(d.get("length", 0.0)))
            br, tu = d.get("bridge"), d.get("tunnel")
            flat.append(bool(br and br != "no") or bool(tu and tu != "no"))
        return cls(np.array([Gp.nodes[n]["x"] for n in nodes]), np.array([Gp.nodes[n]["y"] for n in nodes]),
                   np.array([G.nodes[n]["x"] for n in nodes]), np.array([G.nodes[n]["y"] for n in nodes]),
                   np.array(u), np.array(v), np.array(ln), np.array(flat), "OSM")

    def set_elevation(self) -> None:
        self.z, self.dem_stats = D.elevation(self.lon, self.lat)
        # 標高が引けない節点は近くの節点の値で埋める
        bad = np.isnan(self.z)
        if bad.any() and (~bad).any():
            t = cKDTree(np.c_[self.x[~bad], self.y[~bad]])
            _, j = t.query(np.c_[self.x[bad], self.y[bad]])
            self.z[bad] = self.z[~bad][j]

    def grade(self) -> np.ndarray:
        g = (self.z[self.v] - self.z[self.u]) / self.length
        g[self.flat_edge] = 0.0
        return g

    def matrix(self, slope: bool) -> csr_matrix:
        w = self.length * (slope_factor(self.grade()) if slope else 1.0)
        # 同じ 2 点を結ぶ辺が複数あれば短い方（csr は和になるので、先に最小を取る）
        df = pd.DataFrame({"u": self.u, "v": self.v, "w": w}).groupby(["u", "v"], as_index=False)["w"].min()
        return csr_matrix((df["w"].to_numpy(), (df["u"].to_numpy(), df["v"].to_numpy())), shape=(self.n, self.n))

    def snap(self, x: np.ndarray, y: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        d, i = self.tree.query(np.c_[x, y])
        return i, d


def dist_from_sources(m: csr_matrix, src: np.ndarray, limit: float = LIMIT_M, both: bool = True) -> np.ndarray:
    """いちばん近い出発点からの最短距離（節点ごと）。both=True なら 行き（出発点 → 節点）と帰り（節点 → 出発点）の
    遠い方（歩く網の行き帰りで坂の重みが違うため）。"""
    src = np.unique(src)
    a = dijkstra(m, directed=True, indices=src, min_only=True, limit=limit)
    if not both:
        return a
    b = dijkstra(m.T.tocsr(), directed=True, indices=src, min_only=True, limit=limit)
    return np.maximum(a, b)


def allocate_population(net: WalkNet, mesh: pd.DataFrame) -> tuple[np.ndarray, np.ndarray]:
    """メッシュの人口を歩く道の節点に均等に配る。返り値: (節点ごとの人口, 節点ごとのメッシュ番号の添字 −1 = なし)。"""
    from pyproj import Transformer
    tr = Transformer.from_crs(D.CRS_LL, D.CRS_M, always_xy=True)
    pop = np.zeros(net.n)
    mesh_of = np.full(net.n, -1)
    # 節点の経緯度 → メッシュの行（メッシュの辺で探す）
    key = {m: i for i, m in enumerate(mesh["mesh"])}
    codes = mesh250_code(net.lon, net.lat)
    idx = np.array([key.get(c, -1) for c in codes])
    mesh_of[:] = idx
    cnt = np.bincount(idx[idx >= 0], minlength=len(mesh))
    p = mesh["pop"].to_numpy(float)
    has = idx >= 0
    pop[has] = p[idx[has]] / cnt[idx[has]]
    # 節点の無いメッシュは中心に最も近い節点へ
    empty = np.flatnonzero((cnt == 0) & (p > 0))
    if len(empty):
        cx, cy = tr.transform(mesh["lon"].to_numpy()[empty], mesh["lat"].to_numpy()[empty])
        j, _ = net.snap(np.asarray(cx), np.asarray(cy))
        np.add.at(pop, j, p[empty])
    return pop, mesh_of


def mesh250_code(lon: np.ndarray, lat: np.ndarray) -> list[str]:
    """経緯度 → 250 m メッシュのコード（10 桁）。jp_data.mesh250_bounds の逆。"""
    lon, lat = np.asarray(lon, float), np.asarray(lat, float)
    p = np.floor(lat * 1.5).astype(int)
    u = np.floor(lon - 100).astype(int)
    rl, ro = lat * 1.5 - p, lon - 100 - u
    q, v = np.floor(rl * 8).astype(int), np.floor(ro * 8).astype(int)
    rl, ro = rl * 8 - q, ro * 8 - v
    r, w = np.floor(rl * 10).astype(int), np.floor(ro * 10).astype(int)
    rl, ro = rl * 10 - r, ro * 10 - w
    out = [f"{a:02d}{b:02d}{c}{d}{e}{f}" for a, b, c, d, e, f in zip(p, u, q, v, r, w, strict=True)]
    for _ in range(2):
        s, t = np.floor(rl * 2).astype(int), np.floor(ro * 2).astype(int)
        rl, ro = rl * 2 - s, ro * 2 - t
        dig = 1 + s * 2 + t
        out = [o + str(k) for o, k in zip(out, dig, strict=True)]
    return out


def far_summary(pop: np.ndarray, dist: np.ndarray, thresholds=(300, 400)) -> dict:
    total = float(pop.sum())
    return {f"far_{int(t)}": {"people": round(float(pop[dist > t].sum())), "share": round(float(pop[dist > t].sum()) / total, 4)}
            for t in thresholds} | {"population": round(total)}


def stops_xy(stops: pd.DataFrame) -> tuple[np.ndarray, np.ndarray]:
    from pyproj import Transformer
    tr = Transformer.from_crs(D.CRS_LL, D.CRS_M, always_xy=True)
    x, y = tr.transform(stops["lon"].to_numpy(), stops["lat"].to_numpy())
    return np.asarray(x), np.asarray(y)


def access_flat(net: WalkNet, stops: pd.DataFrame) -> np.ndarray:
    """既存のバス停からの平地の道のり（access の flat と同じ数え方。停留所を絞ったときに使う）。"""
    x, y = stops_xy(stops)
    j, off = net.snap(x, y)
    return dist_from_sources(net.matrix(False), j[off <= 100], both=False)


def access(net: WalkNet, stops: pd.DataFrame) -> dict:
    """既存のバス停からの距離（平地・坂あり）。バス停から節点までの寄せの距離も足す。"""
    x, y = stops_xy(stops)
    j, off = net.snap(x, y)
    # 寄せの距離が 100 m を超えるバス停は網の外（市外の遠く・高速道路上など）なので使わない
    ok = off <= 100
    out = {}
    for name, slope in (("flat", False), ("slope", True)):
        m = net.matrix(slope)
        out[name] = dist_from_sources(m, j[ok], both=slope) if slope else dist_from_sources(m, j[ok], both=False)
    out["n_stops_used"] = int(ok.sum())
    # 参考: 直線距離（よくある「バス停から半径 300 m」の数え方。道のりより短く出る）
    out["straight"], _ = cKDTree(np.c_[x[ok], y[ok]]).query(np.c_[net.x, net.y])
    return out


