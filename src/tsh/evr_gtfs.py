"""既存バス路線の EV 化シミュレータ: GTFS / GTFS-JP を読み、代表の 1 日の便・経路パターン・線の形を作る。

GTFS の決まり（ファイルと列の意味）は公式の Reference に従う: https://gtfs.org/documentation/schedule/reference/
日本のバスの拡張（office_jp.txt、trips.txt の jp_office_id、routes.txt の jp_parent_route_id など）は国土交通省の
「標準的なバス情報フォーマット（GTFS-JP）仕様書」: https://www.mlit.go.jp/sogoseisaku/transport/tk_000067.html

ここでは次のことだけをする（外部ライブラリは numpy と pandas）:
  - calendar.txt と calendar_dates.txt から、平日・土曜・休日それぞれの「いちばんよくある運行日の組み合わせ」を選ぶ
  - その日に走る便ごとに、始発・終着の停留所と時刻、停留所の並びを出す
  - 同じ系統で同じ停留所の並びを 1 つの「経路パターン」にまとめる
  - 経路パターンの線の形を shapes.txt から取り、始発〜終着の区間に切る（shapes.txt が無ければ停留所を直線で結ぶ）
"""
from __future__ import annotations

import datetime as dt
import io
import zipfile
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import pandas as pd

from .evr_geo import Proj, cumlen

DOW = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]


@dataclass
class Feed:
    """GTFS の表（ファイル名から .txt を除いた名前 → DataFrame。値はすべて文字列、空欄は ""）。"""
    tables: dict[str, pd.DataFrame] = field(default_factory=dict)
    source: str = ""

    def get(self, name: str) -> pd.DataFrame | None:
        t = self.tables.get(name)
        return t if t is not None and len(t) else None

    def has(self, name: str, col: str | None = None) -> bool:
        t = self.get(name)
        if t is None:
            return False
        return True if col is None else (col in t.columns and (t[col] != "").any())


def _read_csv(raw: bytes) -> pd.DataFrame:
    d = pd.read_csv(io.BytesIO(raw), dtype=str, keep_default_na=False, encoding="utf-8-sig")
    d.columns = [c.strip() for c in d.columns]
    for c in d.columns:
        d[c] = d[c].str.strip()
    return d


def read_feed(path: str | Path) -> Feed:
    """GTFS の zip（または展開したフォルダ）を読む。zip の中がフォルダ 1 段に入っていても読む。"""
    p = Path(path)
    tables: dict[str, pd.DataFrame] = {}
    if p.is_dir():
        for f in sorted(p.glob("*.txt")):
            tables[f.stem] = _read_csv(f.read_bytes())
    else:
        with zipfile.ZipFile(p) as z:
            for name in z.namelist():
                if name.lower().endswith(".txt") and not name.startswith("__MACOSX"):
                    tables[Path(name).stem] = _read_csv(z.read(name))
    for need in ("stops", "routes", "trips", "stop_times"):
        if need not in tables:
            raise ValueError(f"GTFS に {need}.txt が無い: {p}")
    if "calendar" not in tables and "calendar_dates" not in tables:
        raise ValueError(f"GTFS に calendar.txt も calendar_dates.txt も無い: {p}")
    return Feed(tables, str(p))


# ---------------------------------------------------------------- 運行日

def _d(s: str) -> dt.date:
    return dt.date(int(s[0:4]), int(s[4:6]), int(s[6:8]))


def active_services(feed: Feed, day: dt.date) -> frozenset:
    """その日に走る service_id の集合。calendar.txt の曜日と期間に、calendar_dates.txt の例外
    （exception_type 1 = 追加、2 = 取り消し）を当てる。"""
    ymd = day.strftime("%Y%m%d")
    out: set[str] = set()
    cal = feed.get("calendar")
    if cal is not None:
        m = (cal["start_date"] <= ymd) & (cal["end_date"] >= ymd) & (cal[DOW[day.weekday()]] == "1")
        out |= set(cal.loc[m, "service_id"])
    cd = feed.get("calendar_dates")
    if cd is not None:
        x = cd[cd["date"] == ymd]
        out |= set(x.loc[x["exception_type"] == "1", "service_id"])
        out -= set(x.loc[x["exception_type"] == "2", "service_id"])
    return frozenset(out)


def feed_period(feed: Feed) -> tuple[dt.date, dt.date]:
    """フィードの有効期間。feed_info.txt があればそれ、無ければ calendar の最小〜最大。"""
    fi = feed.get("feed_info")
    if fi is not None and {"feed_start_date", "feed_end_date"} <= set(fi.columns) and fi["feed_start_date"].iloc[0]:
        return _d(fi["feed_start_date"].iloc[0]), _d(fi["feed_end_date"].iloc[0])
    lo, hi = [], []
    cal = feed.get("calendar")
    if cal is not None:
        lo.append(cal["start_date"].min())
        hi.append(cal["end_date"].max())
    cd = feed.get("calendar_dates")
    if cd is not None:
        lo.append(cd["date"].min())
        hi.append(cd["date"].max())
    return _d(min(lo)), _d(max(hi))


def service_days(feed: Feed, start: dt.date | None = None, weeks: int = 10) -> dict[str, dict]:
    """平日・土曜・休日の代表日を選ぶ。

    期間の初めから weeks 週間の毎日について active_services を出し、火〜木（平日）、土曜、日曜のそれぞれで
    「いちばん多く現れる service_id の組み合わせ」を代表にする。祝日や年末年始の特別ダイヤは少数派なので外れる。
    返り値: {"weekday": {"date": "YYYYMMDD", "services": [...], "days": その組み合わせの日数}, "saturday": …, "holiday": …}
    """
    lo, hi = feed_period(feed)
    start = max(start or lo, lo)
    days = [start + dt.timedelta(n) for n in range(weeks * 7) if start + dt.timedelta(n) <= hi]
    groups = {"weekday": (1, 2, 3), "saturday": (5,), "holiday": (6,)}
    out: dict[str, dict] = {}
    for name, dows in groups.items():
        sets = [(d, active_services(feed, d)) for d in days if d.weekday() in dows]
        sets = [(d, s) for d, s in sets if s]
        if not sets:
            continue
        top, n = Counter(s for _, s in sets).most_common(1)[0]
        first = next(d for d, s in sets if s == top)
        out[name] = {"date": first.strftime("%Y%m%d"), "services": sorted(top), "days": n}
    if "weekday" not in out:
        raise ValueError("平日の運行日が見つからない（calendar.txt の期間と曜日を確認）")
    return out


# ---------------------------------------------------------------- 便

def hms_to_min(s: pd.Series) -> np.ndarray:
    """"HH:MM:SS"（24 時を超えてよい）→ 0 時からの分。空欄は NaN。"""
    p = s.str.split(":", expand=True)
    if p.shape[1] < 2:
        return np.full(len(s), np.nan)
    h = pd.to_numeric(p[0], errors="coerce")
    m = pd.to_numeric(p[1], errors="coerce")
    sec = pd.to_numeric(p[2], errors="coerce").fillna(0) if p.shape[1] > 2 else 0.0
    return (h * 60 + m + sec / 60).to_numpy(float)


def day_trips(feed: Feed, services: list[str]) -> pd.DataFrame:
    """その service_id の便の表（1 行 = 1 便）。列: trip_id, route_id, service_id, shape_id, direction_id, headsign,
    office_id（GTFS-JP の jp_office_id）, block_id, dep, arr（分）, first_stop, last_stop, n_stops, stops（stop_id の組）。
    時刻の無い便、停留所が 1 つだけの便は外す。"""
    tr = feed.tables["trips"]
    tr = tr[tr["service_id"].isin(set(services))].copy()
    st = feed.tables["stop_times"]
    st = st[st["trip_id"].isin(set(tr["trip_id"]))].copy()
    st["seq"] = pd.to_numeric(st["stop_sequence"], errors="coerce")
    st = st.dropna(subset=["seq"]).sort_values(["trip_id", "seq"], kind="stable")
    dep = hms_to_min(st["departure_time"])
    arr = hms_to_min(st["arrival_time"])
    st["dep"] = np.where(np.isnan(dep), arr, dep)
    st["arr"] = np.where(np.isnan(arr), dep, arr)
    g = st.groupby("trip_id", sort=False)
    agg = pd.DataFrame({
        "dep": g["dep"].first(), "arr": g["arr"].last(),
        "first_stop": g["stop_id"].first(), "last_stop": g["stop_id"].last(),
        "n_stops": g["stop_id"].size(), "stops": g["stop_id"].agg(tuple),
    })
    out = tr.merge(agg, left_on="trip_id", right_index=True, how="inner")
    for col, src in (("shape_id", "shape_id"), ("direction_id", "direction_id"), ("headsign", "trip_headsign"),
                     ("office_id", "jp_office_id"), ("block_id", "block_id")):
        out[col] = out[src] if src in out.columns else ""
    out = out[(out["n_stops"] >= 2) & out["dep"].notna() & out["arr"].notna() & (out["arr"] >= out["dep"])]
    cols = ["trip_id", "route_id", "service_id", "shape_id", "direction_id", "headsign", "office_id", "block_id",
            "dep", "arr", "first_stop", "last_stop", "n_stops", "stops"]
    return out[cols].sort_values(["dep", "trip_id"], kind="stable").reset_index(drop=True)


def route_groups(feed: Feed, group_by: str = "auto") -> pd.DataFrame:
    """route_id → 系統（アプリで 1 つの「路線」として見せる単位）。

    group_by: "short_name"（route_short_name）、"parent"（GTFS-JP の jp_parent_route_id）、"long_name"、"route_id"、
    "auto"（short_name が入っていればそれ、無ければ parent、long_name、route_id の順）。
    返り値の列: route_id, group（まとめる鍵）, name（表示名）, long_name。"""
    r = feed.tables["routes"].copy()
    for c in ("route_short_name", "route_long_name", "jp_parent_route_id"):
        if c not in r.columns:
            r[c] = ""
    if group_by == "auto":
        if (r["route_short_name"] != "").mean() > 0.9:
            group_by = "short_name"
        elif (r["jp_parent_route_id"] != "").mean() > 0.9:
            group_by = "parent"
        elif (r["route_long_name"] != "").mean() > 0.9:
            group_by = "long_name"
        else:
            group_by = "route_id"
    key = {"short_name": "route_short_name", "parent": "jp_parent_route_id", "long_name": "route_long_name",
           "route_id": "route_id"}[group_by]
    r["group"] = np.where(r[key] != "", r[key], r["route_id"])
    r["name"] = np.where(r["route_short_name"] != "", r["route_short_name"],
                         np.where(r["route_long_name"] != "", r["route_long_name"], r["group"]))
    if group_by != "short_name":
        # 鍵が系統番号でないとき、同じ鍵の中でいちばん多い表示名を使う
        r["name"] = r.groupby("group")["name"].transform(lambda s: s.mode().iloc[0])
    r = r.rename(columns={"route_long_name": "long_name"})
    return r[["route_id", "group", "name", "long_name"]]


# ---------------------------------------------------------------- 経路パターン

def add_patterns(trips: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    """同じ route_id で同じ停留所の並びの便を 1 つの経路パターンにする。

    返り値: (便の表に pattern（番号）を足したもの, パターンの表)。パターンの表の列:
    pattern, route_id, stops, first_stop, last_stop, n_stops, shape_id（いちばん多いもの）, headsign, trips（便数）,
    run_min（所要時間の中央値）。"""
    key = list(zip(trips["route_id"], trips["stops"]))
    codes, uniq = pd.factorize(pd.Series(key, dtype=object), sort=False)
    t = trips.copy()
    t["pattern"] = codes
    t["run"] = t["arr"] - t["dep"]
    rows = []
    for pid, g in t.groupby("pattern", sort=True):
        r0 = g.iloc[0]
        mode = lambda s: (s[s != ""].mode().iloc[0] if (s != "").any() else "")   # noqa: E731
        rows.append({"pattern": int(pid), "route_id": r0["route_id"], "stops": r0["stops"],
                     "first_stop": r0["first_stop"], "last_stop": r0["last_stop"], "n_stops": int(r0["n_stops"]),
                     "shape_id": mode(g["shape_id"]), "headsign": mode(g["headsign"]), "trips": int(len(g)),
                     "run_min": float(g["run"].median())})
    return t.drop(columns="run"), pd.DataFrame(rows)


def shape_index(feed: Feed) -> dict[str, tuple[np.ndarray, np.ndarray]]:
    """shapes.txt → shape_id ごとの (経度の列, 緯度の列)。shape_pt_sequence の順。"""
    sh = feed.get("shapes")
    if sh is None:
        return {}
    sh = sh.assign(seq=pd.to_numeric(sh["shape_pt_sequence"], errors="coerce"),
                   lon=pd.to_numeric(sh["shape_pt_lon"], errors="coerce"),
                   lat=pd.to_numeric(sh["shape_pt_lat"], errors="coerce")).dropna(subset=["seq", "lon", "lat"])
    sh = sh.sort_values(["shape_id", "seq"], kind="stable")
    return {sid: (g["lon"].to_numpy(), g["lat"].to_numpy()) for sid, g in sh.groupby("shape_id", sort=False)}


def stop_table(feed: Feed) -> pd.DataFrame:
    """停留所（stop_id を添字にした表。列: name, lon, lat, parent）。"""
    s = feed.tables["stops"]
    d = pd.DataFrame({"name": s["stop_name"].to_numpy(),
                      "lon": pd.to_numeric(s["stop_lon"], errors="coerce").to_numpy(),
                      "lat": pd.to_numeric(s["stop_lat"], errors="coerce").to_numpy(),
                      "parent": (s["parent_station"] if "parent_station" in s.columns else "")},
                     index=s["stop_id"].to_numpy())
    return d[~d.index.duplicated()]


def cut_shape(sx: np.ndarray, sy: np.ndarray, first_xy: tuple[float, float], last_xy: tuple[float, float],
              slack: float = 15.0, max_off: float = 150.0) -> tuple[np.ndarray, np.ndarray, bool]:
    """線の形（m 単位の x, y）を、始発の停留所に近い点から終着の停留所に近い点までに切る。

    循環線（始発と終着が同じ場所）では、始発は「近い点のうち最初のもの」、終着は「近い点のうち最後のもの」を取る。
    停留所が線から max_off より離れている、または切った結果が逆順になるときは切らずに全体を返す（3 つ目の返り値 False）。
    """
    d0 = np.hypot(sx - first_xy[0], sy - first_xy[1])
    d1 = np.hypot(sx - last_xy[0], sy - last_xy[1])
    if d0.min() > max_off or d1.min() > max_off:
        return sx, sy, False
    i0 = int(np.flatnonzero(d0 <= d0.min() + slack)[0])
    i1 = int(np.flatnonzero(d1 <= d1.min() + slack)[-1])
    if i1 <= i0:
        return sx, sy, False
    return sx[i0:i1 + 1], sy[i0:i1 + 1], True


def pattern_lines(pats: pd.DataFrame, feed: Feed, proj: Proj) -> list[dict]:
    """経路パターンごとの線。返り値の各要素: {"x", "y"（m）, "km", "source"}。

    source は "shape"（shapes.txt を始発〜終着で切った）、"shape_full"（切れなかったので全体）、
    "stops"（shapes.txt が無く、停留所を直線で結んだ。実際の道のりより短い）。"""
    shapes = shape_index(feed)
    stops = stop_table(feed)
    sx_all, sy_all = proj.xy(stops["lon"].to_numpy(), stops["lat"].to_numpy())
    pos = {sid: (float(x), float(y)) for sid, x, y in zip(stops.index, sx_all, sy_all)}
    cache: dict[str, tuple[np.ndarray, np.ndarray]] = {}
    out = []
    for p in pats.itertuples():
        pts = [pos[s] for s in p.stops if s in pos and not np.isnan(pos[s][0])]
        if p.shape_id and p.shape_id in shapes:
            if p.shape_id not in cache:
                lon, lat = shapes[p.shape_id]
                cache[p.shape_id] = proj.xy(lon, lat)
            x, y = cache[p.shape_id]
            if len(pts) >= 2 and len(x) >= 2:
                x, y, ok = cut_shape(x, y, pts[0], pts[-1])
            else:
                ok = False
            src = "shape" if ok else "shape_full"
        else:
            x = np.array([q[0] for q in pts])
            y = np.array([q[1] for q in pts])
            src = "stops"
        if len(x) < 2:
            x, y = np.array([0.0, 0.0]), np.array([0.0, 0.0])
        out.append({"x": np.asarray(x, float), "y": np.asarray(y, float),
                    "km": float(cumlen(np.asarray(x, float), np.asarray(y, float))[-1]) / 1000.0, "source": src})
    return out


def describe(feed: Feed) -> dict:
    """フィードの見出し（事業者名、版、期間、表の行数）。アプリの「データ」欄に出す。"""
    info: dict = {"files": {k: int(len(v)) for k, v in sorted(feed.tables.items())}}
    ag = feed.get("agency")
    if ag is not None:
        info["agency"] = ag["agency_name"].iloc[0]
    fi = feed.get("feed_info")
    if fi is not None:
        row = fi.iloc[0]
        for k in ("feed_publisher_name", "feed_version", "feed_start_date", "feed_end_date"):
            if k in fi.columns:
                info[k] = row[k]
    return info
