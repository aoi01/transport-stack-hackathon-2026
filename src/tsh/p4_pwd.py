"""問題4: デリー州 PWD（Public Works Department）の道路台帳を、道幅の根拠として取り込む。

PWD は道路用地の幅（ROW）が 60 ft（約 18 m）以上の道を管理している（それより狭い住宅地の道は MCD）。
PWD のサイトには、道ごとの ROW と車線数の表（API）と、道の線（KML、Google Earth で引いたもの）がある。

  - 表  : https://www.pwddelhi.gov.in/api/maintenance/roads/search （1,297 本、2026-12-03 取得）
          列 road_name, right_of_way_m, no_of_lanes, total_length_km, starting_point, end_point ほか
  - 線  : https://www.pwddelhi.gov.in/map/kml_index.json → /map/kml/<区>/<担当>.kml（129 ファイル、約 1,140 本）

表と線は道路名でしか結べない。名前を正規化して完全一致、無ければ似た名前（類似度 0.85 以上）で結び、
同じ名前で ROW が食い違う道は落とす（2026-12-03: 572 本・668 km が結べた）。

使い方: python -m tsh.p4_pwd → data/raw/pwd/pwd_roads.json（表）、data/raw/pwd/kml/、data/raw/pwd/pwd_roads.geojson
"""
from __future__ import annotations

import difflib
import json
import re
import sys
import time
import urllib.parse
from pathlib import Path

import requests

from . import common as C

BASE = "https://www.pwddelhi.gov.in"
OUT = C.ROOT / "data/raw/pwd"
HEADERS = {"User-Agent": "Mozilla/5.0", "X-Requested-With": "XMLHttpRequest",
           "Referer": f"{BASE}/maintenance-inventory/roads-with-pwd"}
FUZZY_CUTOFF = 0.85
MIN_ROW_M = 5.0          # これより小さい ROW は入力の誤り（0.22 m など）とみなして使わない


def fetch_table(out: Path = OUT, page_size: int = 100, pause_s: float = 0.5) -> list[dict]:
    """PWD の道路の表を全ページ取る。"""
    rows: list[dict] = []
    page = 1
    while True:
        r = requests.get(f"{BASE}/api/maintenance/roads/search", params={"page": page, "limit": page_size},
                         headers=HEADERS, timeout=60)
        r.raise_for_status()
        d = r.json()["data"]
        rows += d["roads"]
        if page >= d["pagination"]["total_pages"]:
            break
        page += 1
        time.sleep(pause_s)
    out.mkdir(parents=True, exist_ok=True)
    (out / "pwd_roads.json").write_text(json.dumps(rows, ensure_ascii=False), encoding="utf-8")
    return rows


def fetch_kml(out: Path = OUT, pause_s: float = 0.2) -> list[Path]:
    """KML の一覧を取り、全部を data/raw/pwd/kml/ に保存する。"""
    idx = requests.get(f"{BASE}/map/kml_index.json", headers={"User-Agent": "Mozilla/5.0"}, timeout=60).json()
    d = out / "kml"
    d.mkdir(parents=True, exist_ok=True)
    files = []
    n = 0
    for paths in idx.values():
        for p in paths:
            f = d / f"{n:03d}.kml"
            n += 1
            if not f.exists():
                r = requests.get(BASE + "/map" + urllib.parse.quote(p), headers={"User-Agent": "Mozilla/5.0"},
                                 timeout=90)
                if r.ok and b"<kml" in r.content[:500]:
                    f.write_bytes(r.content)
                time.sleep(pause_s)
            if f.exists():
                files.append(f)
    return files


def norm_name(s: str | None) -> str:
    """道路名の正規化。小文字にし、road / marg / to などのありふれた語と記号を落とす。"""
    s = (s or "").lower()
    s = re.sub(r"\b(road|marg|rd|the|to|from|and)\b", " ", s)
    return re.sub(r"[^a-z0-9]+", " ", s).strip()


def kml_lines(text: str) -> list[tuple[str, list[tuple[float, float]]]]:
    """KML の文字列 → [(道路名, [(経度, 緯度), ...]), ...]。LineString だけを取る。"""
    out = []
    for m in re.finditer(r"<Placemark\b[^>]*>(.*?)</Placemark>", text, flags=re.DOTALL):
        body = m.group(1)
        nm = re.search(r"<name>(.*?)</name>", body, flags=re.DOTALL)
        name = nm.group(1).strip() if nm else ""
        for c in re.findall(r"<LineString>.*?<coordinates>(.*?)</coordinates>", body, flags=re.DOTALL):
            pts = [tuple(map(float, x.split(",")[:2])) for x in c.split()]
            if len(pts) >= 2:
                out.append((name, pts))
    return out


def match(rows: list[dict], lines: list[tuple[str, list]]) -> list[dict]:
    """表と線を道路名で結ぶ。ROW が食い違う同名の道と、ROW の無い道は落とす。"""
    by_name: dict[str, list[dict]] = {}
    for r in rows:
        if r.get("right_of_way_m") and r["right_of_way_m"] >= MIN_ROW_M:
            by_name.setdefault(norm_name(r["road_name"]), []).append(r)
    keys = list(by_name)
    out = []
    for name, pts in lines:
        k = norm_name(name)
        how = "exact"
        if k not in by_name:
            cand = difflib.get_close_matches(k, keys, n=1, cutoff=FUZZY_CUTOFF)
            if not cand:
                continue
            k, how = cand[0], "fuzzy"
        rs = by_name[k]
        if len({x["right_of_way_m"] for x in rs}) > 1:
            continue
        r = rs[0]
        out.append({"kml_name": name, "road_name": r["road_name"], "row_m": float(r["right_of_way_m"]),
                    "lanes": r.get("no_of_lanes"), "match": how, "coords": pts})
    return out


def build(out: Path = OUT, refetch: bool = False) -> dict:
    tbl = out / "pwd_roads.json"
    rows = fetch_table(out) if refetch or not tbl.exists() else json.loads(tbl.read_text(encoding="utf-8"))
    kml_dir = out / "kml"
    files = fetch_kml(out) if refetch or not kml_dir.exists() else sorted(kml_dir.glob("*.kml"))
    lines = [ln for f in files for ln in kml_lines(f.read_text(encoding="utf-8", errors="ignore"))]
    m = match(rows, lines)
    fc = {"type": "FeatureCollection", "features": [
        {"type": "Feature", "geometry": {"type": "LineString", "coordinates": x.pop("coords")}, "properties": x}
        for x in m]}
    (out / "pwd_roads.geojson").write_text(json.dumps(fc, ensure_ascii=False), encoding="utf-8")
    return {"table_roads": len(rows), "kml_lines": len(lines), "matched_lines": len(m),
            "matched_exact": sum(f["properties"]["match"] == "exact" for f in fc["features"])}


def load(path: Path = OUT / "pwd_roads.geojson"):
    """取り込んだ PWD の線（GeoDataFrame、EPSG:4326）。無ければ None。"""
    if not path.exists():
        return None
    import geopandas as gpd
    return gpd.read_file(path)


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    print(json.dumps(build(refetch="--refetch" in sys.argv), ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
