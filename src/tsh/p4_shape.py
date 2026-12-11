"""問題4: デモの地図に描く路線の線を、道の形に沿わせる（描き方だけ。計画と数は変えない）。

計画の路線は「交差点（道の網の節点）を順に通る」形で持っていて、feeder_routes.geojson の線は節点の座標を
直線で結んだもの。交差点の間で道が曲がっていると、地図の上では線が建物を横切って見える。
ここでは、続く 2 つの節点を結ぶ道（計画が使った道の表と同じもの）の形で、その直線を置き換える。
道の長さ・カバーする人・時刻表などの数は一切変えない（docs/p4/data.json の線の座標だけを書き換える）。

python -m tsh.p4_shape          → docs/p4/data.json の路線の線を道なりにする（data/ の道の表が要る）
python -m tsh.p4_shape --check  → 書き換えずに、置き換えられる区間の割合だけ出す
python -m tsh.p4_shape --min-share 0.9 → osmnx の網で流すとき（引けない区間は直線のまま）

道の表: data/processed_v2/p4_final_oneway/roads.parquet（tsh.p4_data.ROADS_ONEWAY。計画が網を作った表）。
無ければ data/raw/osm/delhi_drive.graphml（tsh.p4_roads.OSM_GRAPH、osmnx の網）を使う。
tsh.p4_demo で data.json を作り直したら、もう一度これを流す。
"""
from __future__ import annotations

import json
import math
import sys
from collections.abc import Iterable

from . import common as C

DEMO = C.ROOT / "docs" / "p4" / "data.json"
NDIGITS = 6          # feeder_routes.geojson と同じ（約 0.1 m）


def _key(p) -> tuple[int, int]:
    return round(p[0] * 10 ** NDIGITS), round(p[1] * 10 ** NDIGITS)


def _metres(a, b) -> float:
    """経緯度の 2 点の距離（m。デリーの範囲では十分な近似）。"""
    la = math.radians((a[1] + b[1]) / 2)
    return 6_371_000 * math.hypot(math.radians(b[0] - a[0]) * math.cos(la), math.radians(b[1] - a[1]))


def line_m(coords) -> float:
    return sum(_metres(coords[i], coords[i + 1]) for i in range(len(coords) - 1))


def edge_index(edges: Iterable[tuple[list, float]]) -> dict:
    """道の形の引き当て表: (始点の鍵, 終点の鍵) → (長さ, 座標)。同じ 2 点を結ぶ道が複数あれば短い方
    （計画の網 tsh.p4_data._merge_edge と同じ選び方）。逆向きでも引けるように、逆順の座標も入れる。"""
    idx: dict = {}
    for coords, length in edges:
        coords = [(round(x, NDIGITS), round(y, NDIGITS)) for x, y in coords]
        if len(coords) < 2:
            continue
        a, b = _key(coords[0]), _key(coords[-1])
        for k, cs in (((a, b), coords), ((b, a), coords[::-1])):
            if k not in idx or idx[k][0] > length:
                idx[k] = (float(length), cs)
    return idx


def _find(idx: dict, a, b):
    """節点の鍵が丸めで 1 桁ずれても引けるように、周り 3 × 3 も見る。"""
    ka, kb = _key(a), _key(b)
    if (ka, kb) in idx:
        return idx[(ka, kb)][1]
    for dx in (-1, 0, 1):
        for dy in (-1, 0, 1):
            for ex in (-1, 0, 1):
                for ey in (-1, 0, 1):
                    k = ((ka[0] + dx, ka[1] + dy), (kb[0] + ex, kb[1] + ey))
                    if k in idx:
                        return idx[k][1]
    return None


def shape_line(coords: list, idx: dict) -> tuple[list, int, int]:
    """1 本の線を道なりに。返り値: (新しい座標, 置き換えた区間の数, 区間の数)。
    引けない区間は直線のまま残す（端の座標は元の線と同じにする）。"""
    out = [list(coords[0])]
    hit = 0
    for a, b in zip(coords[:-1], coords[1:], strict=True):
        cs = _find(idx, a, b)
        if cs is None:
            out.append(list(b))
            continue
        hit += 1
        out.extend([list(p) for p in cs[1:-1]])
        out.append(list(b))
    return out, hit, len(coords) - 1


def shape_routes(features: list[dict], idx: dict) -> dict:
    """data.json の路線（GeoJSON の Feature）の線を書き換え、集計を返す。"""
    hit = n = 0
    ratio_before, ratio_after = [], []
    for f in features:
        c = f["geometry"]["coordinates"]
        new, h, k = shape_line(c, idx)
        hit, n = hit + h, n + k
        cyc = f["properties"].get("cycle_km")
        if cyc:
            ratio_before.append(line_m(c) / 1000 / cyc)
            ratio_after.append(line_m(new) / 1000 / cyc)
        f["geometry"]["coordinates"] = new
    med = lambda xs: sorted(xs)[len(xs) // 2] if xs else None  # noqa: E731
    return {"segments": n, "segments_on_road_shape": hit,
            "share_on_road_shape": round(hit / n, 4) if n else None,
            "drawn_over_cycle_km_median_before": med(ratio_before),
            "drawn_over_cycle_km_median_after": med(ratio_after),
            "drawn_over_cycle_km_min_after": min(ratio_after) if ratio_after else None,
            "drawn_over_cycle_km_max_after": max(ratio_after) if ratio_after else None}


def load_edges() -> list[tuple[list, float]]:
    """道の表を経緯度の座標と長さ（m）で読む。計画の表が無ければ osmnx の網。"""
    from . import p4_data as DATA
    if DATA.ROADS_ONEWAY.exists():
        import geopandas as gpd
        e = gpd.read_parquet(DATA.ROADS_ONEWAY, columns=["u", "v", "length", "geometry"]).to_crs("EPSG:4326")
        print(f"道の表: {DATA.ROADS_ONEWAY}（{len(e):,} 本）")
        return [(list(g.coords), float(length)) for g, length in zip(e.geometry, e.length, strict=True)]
    from . import p4_roads as RD
    if RD.OSM_GRAPH.exists():
        import osmnx as ox
        e = ox.graph_to_gdfs(ox.load_graphml(RD.OSM_GRAPH), nodes=False)
        print(f"道の表: {RD.OSM_GRAPH}（{len(e):,} 本。計画の表が無いので osmnx の網）")
        return [(list(g.coords), float(length)) for g, length in zip(e.geometry, e["length"], strict=True)]
    raise FileNotFoundError(f"{DATA.ROADS_ONEWAY} も {RD.OSM_GRAPH} も無い（data/ が要る）")


def main(argv: list[str]) -> None:
    check = "--check" in argv
    # 計画の道の表なら 0.95。osmnx の網（data/raw/osm）は節点の一部が計画と違うので、--min-share 0.9 で流す
    min_share = float(argv[argv.index("--min-share") + 1]) if "--min-share" in argv else 0.95
    data = json.loads(DEMO.read_text(encoding="utf-8"))
    idx = edge_index(load_edges())
    stats = shape_routes(data["routes"]["features"], idx)
    print(json.dumps(stats, ensure_ascii=False, indent=1))
    if stats["share_on_road_shape"] is None or stats["share_on_road_shape"] < min_share:
        sys.exit(f"道の形で置き換えられた区間が少ない（{stats['share_on_road_shape']}）。道の表が計画と違う版かもしれない")
    if check:
        return
    DEMO.write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(f"書いた: {DEMO}")


if __name__ == "__main__":
    main(sys.argv[1:])
