"""DMRC の乗降データの読み込みと、DMRC の駅名を GTFS の駅に対応づける。

Hourly Footfall（Delhi Transport Stack、承認制）の Excel:
  シート Entry と Exit。1 行目に表題、2 行目は空、3 行目が見出し
  （businessday, lineid, Siteid, sitename, TransactionType, HR4 … HR24。Entry だけ businessday と lineid が 2 回ある）。
  HRk は k 時〜k+1 時の人数と読む（HR4 = 0、HR5 > 0 で、始発の 5 時台と合う）。HR24 は翌日の 0 時台。
  乗り換え駅は路線（lineid）ごとに別の行。サンプルでは伏せた値が '…'。

駅名の照合は tsh.stopmatch の鍵（略語の展開、音写のゆれを畳む、番号の食い違いを捨てるガード）を使う。
"""
from __future__ import annotations

import re
from pathlib import Path

import openpyxl
import pandas as pd
from rapidfuzz import fuzz

from . import stopmatch as SM

HOUR_COL = re.compile(r"^HR(\d{1,2})$", re.IGNORECASE)
# DMRC の呼び名に付く、GTFS には無い後ろの語（Kashmere Gate Rail など）
DMRC_SUFFIX = re.compile(r"\s+(rail|metro|metro station)$", re.IGNORECASE)
FUZZY_MIN = 88
# 名前の付け方が大きく違い、文字列では決まらない駅（DMRC の名前 → GTFS の名前）。2024-09〜2025-02 の Footfall と
# 2023-04 の OD で確認。Krishna Park Extension は DMRC の GTFS（2025 年末までの時刻表）に無い
ALIASES = {
    "Anand Vihar Isbt": "Anand Vihar", "Barakhamba Road": "Barakhamba",
    "Brig. Hoshiar Singh": "Brigadier Hoshiyar Singh", "Ghevra": "Ghevra Metro station",
    "JLN Stadium": "Jawahar Lal Nehru Stadium", "Millennium City Centre Gurugram": "Huda City Centre",
    "Raja Nahar Singh Balabgarh": "Raja Nahar Singh", "Ramakrishna Ashram Marg": "RK Ashram Marg",
    "Tughlakabad": "Tughlakabad Station",
    "Belvedere Towers": "Belvedere Towers (Rapid Metro)", "Cyber City": "Cyber City (Rapid Metro)",
    "Moulsari Avenue": "Moulsari Avenue (Rapid Metro)", "Phase 1": "Phase-I (Rapid Metro)",
    "Phase 2": "Phase 2 (Rapid Metro)", "Phase 3": "Phase 3 (Rapid Metro)",
    "Sector 42-43": "Sector 42-43 (Rapid Metro)", "Sector 53-54": "Sector 53-54 (Rapid Metro)",
    "Sector 54 Chowk": "Sector 54 Chowk (Rapid Metro)", "Sector 55-56": "Sector 55-56 (Rapid Metro)",
}


def _sheet_rows(ws) -> tuple[list[str], list[tuple]]:
    rows = list(ws.iter_rows(values_only=True))
    for i, r in enumerate(rows):
        cells = [str(c).strip().lower() if c is not None else "" for c in r]
        if "sitename" in cells:
            return [str(c).strip() if c is not None else "" for c in r], rows[i + 1:]
    raise ValueError(f"シート {ws.title} に見出し（sitename）が無い")


FOOTFALL_COLUMNS = ["date", "line_id", "site_id", "site_name", "code", "kind", "hour", "count"]
MONTH_SHEET = re.compile(r"^[a-z]+_\d{4}_(entry|exit)$")


def _col(low: list[str], *names: str) -> int | None:
    """見出しの位置。同じ見出しが 2 回あるときは後ろ（サンプルの Entry は businessday と lineid が 2 回）。"""
    for name in names:
        hits = [i for i, h in enumerate(low) if h == name]
        if hits:
            return max(hits)
    return None


def _sheet_long(ws, kind: str) -> pd.DataFrame:
    """1 枚のシートを縦長にする。サンプル（lineid, Siteid, sitename）と本番（linename, sitename,
    station name, station code）の両方の見出しを読む。駅名は「station name」があればそちら（表記がきれい）。"""
    header, body = _sheet_rows(ws)
    low = [h.lower() for h in header]
    day_i, line_i = _col(low, "businessday"), _col(low, "lineid", "linename")
    site_i, code_i = _col(low, "siteid"), _col(low, "station code")
    name_i = _col(low, "station name", "sitename")
    hours = [(i, int(HOUR_COL.match(h).group(1))) for i, h in enumerate(header) if HOUR_COL.match(h)]

    def cell(r, i):
        return r[i] if i is not None and i < len(r) else None

    recs = []
    for r in body:
        name = cell(r, name_i)
        if not isinstance(name, str) or not name.strip() or name.strip() == "…":
            continue
        day = pd.to_datetime(cell(r, day_i), errors="coerce")
        if pd.isna(day):
            continue
        code = cell(r, code_i)
        code = str(code).strip() if code is not None else None
        for i, h in hours:
            v = cell(r, i)
            if isinstance(v, (int, float)) and not isinstance(v, bool):
                recs.append((day.date(), cell(r, line_i), cell(r, site_i), name.strip(), code, kind, h % 24,
                             float(v)))
    return pd.DataFrame(recs, columns=FOOTFALL_COLUMNS)


def read_footfall(path: Path | str) -> pd.DataFrame:
    """Hourly Footfall の Excel を縦長の表（日、路線、駅、略号、入場/出場、時、人数）にする。

    サンプル: シート Entry と Exit。本番（2024-09〜2025-02）: 月ごとの september_2024_entry などのシート。"""
    wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    try:
        names = {ws.title.strip().lower(): ws for ws in wb.worksheets}
        if "entry" in names and "exit" in names:
            sheets = [(names["entry"], "entry"), (names["exit"], "exit")]
        else:
            sheets = [(ws, MONTH_SHEET.match(t).group(1)) for t, ws in names.items() if MONTH_SHEET.match(t)]
        if not sheets:
            raise ValueError(f"{path} に Entry と Exit のシート（または <月>_entry / <月>_exit）が要る")
        return pd.concat([_sheet_long(ws, kind) for ws, kind in sheets], ignore_index=True)
    finally:
        wb.close()


def read_station_index(path: Path | str) -> pd.DataFrame:
    """本番の Excel の Index シート（路線、駅名、略号）。Monthly OD の略号を駅名に直すのに使う。"""
    wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    try:
        if "Index" not in wb.sheetnames:
            raise ValueError(f"{path} に Index のシートが無い")
        rows = list(wb["Index"].iter_rows(values_only=True))
    finally:
        wb.close()
    low = [str(c).strip().lower() for c in rows[0]]
    ln, nm, cd = _col(low, "linename"), _col(low, "station name", "sitename"), _col(low, "station code")
    recs = [(r[ln], str(r[nm]).strip(), str(r[cd]).strip()) for r in rows[1:] if r[cd] and r[nm]]
    return pd.DataFrame(recs, columns=["line_name", "station_name", "code"])


# Monthly OD の略号の表記ゆれ（Index に無い書き方 → Index の略号）。2023 年 4 月の OD で確認
CODE_FIXES = {"IT0": "ITO", "MVPI": "MVP1", "DW9": "DW", "BCGN": "BCGN-8", "KNR.": "KNR-5"}


def code_to_name(code: str, index: dict[str, str]) -> str:
    """Monthly OD の略号 → 駅名。乗り換え駅の路線別の書き方（HKS-8、MDHS-6）や表記ゆれも、同じ駅名に寄せる。
    略号として見つからないもの（ラピッドメトロは駅名がそのまま入っている）は、そのまま駅名とみなす。"""
    c = str(code).strip()
    if c in index:
        return index[c]
    if c in CODE_FIXES and CODE_FIXES[c] in index:
        return index[CODE_FIXES[c]]
    base = re.split(r"[-.]", c)[0]
    if base in index:
        return index[base]
    same = {v for k, v in index.items() if re.split(r"[-.]", k)[0] == base}
    if len(same) == 1:
        return same.pop()
    return c


def read_od(path: Path | str) -> pd.DataFrame:
    """Monthly OD の CSV（1 列目が出発の略号、見出しが到着の略号の行列）を縦長（o_code, d_code, trips）にする。
    0 と空は落とす。"""
    m = pd.read_csv(path)
    first = m.columns[0]
    m[first] = m[first].astype(str).str.strip()
    m.columns = [first] + [str(c).strip() for c in m.columns[1:]]
    long = m.melt(id_vars=first, var_name="d_code", value_name="trips").rename(columns={first: "o_code"})
    long["trips"] = pd.to_numeric(long.trips, errors="coerce")
    long = long[long.trips > 0]
    return long.groupby(["o_code", "d_code"], as_index=False).trips.sum()


def _clean(name: str) -> str:
    return DMRC_SUFFIX.sub("", str(name).strip())


def _match_one(name: str, cands: list[tuple[int, str, dict]]) -> tuple[object, str, float]:
    alias = ALIASES.get(str(name).strip())
    if alias is not None:
        hits = [sid for sid, n, _ in cands if n == alias]
        if len(hits) == 1:
            return hits[0], "alias", 100.0
    k = SM.keys(_clean(name))
    for how, key in (("exact", "k0"), ("rule", "k1"), ("rule", "k2")):
        hits = {sid for sid, _, ck in cands if ck[key] == k[key]}
        if len(hits) == 1:
            return hits.pop(), how, 100.0
        if len(hits) > 1:
            return pd.NA, "ambiguous", 100.0
    scored = sorted(((max(fuzz.ratio(k["k2"], ck["k2"]), fuzz.token_sort_ratio(k["n1"], ck["n1"])), sid)
                     for sid, _, ck in cands if SM.guard_ok(k, ck)), reverse=True)
    if scored and scored[0][0] >= FUZZY_MIN and (len(scored) == 1 or scored[1][0] < scored[0][0]):
        return scored[0][1], "fuzzy", float(scored[0][0])
    return pd.NA, "none", float(scored[0][0]) if scored else 0.0


def match_stations(names, stops: pd.DataFrame) -> pd.DataFrame:
    """DMRC の駅名 → GTFS の stop_id。決まらない名前は stop_id が欠損（how = none / ambiguous）。"""
    cands = [(int(sid), n, SM.keys(str(n))) for sid, n in zip(stops.stop_id, stops.stop_name, strict=True)]
    out = [(n, *_match_one(n, cands)) for n in sorted(set(names))]
    df = pd.DataFrame(out, columns=["site_name", "stop_id", "how", "score"])
    df["stop_id"] = df.stop_id.astype("Int64")
    return df


def station_hourly(footfall: pd.DataFrame, names: pd.DataFrame) -> pd.DataFrame:
    """駅（GTFS）× 日 × 入場/出場 × 時の人数。乗り換え駅は路線をまたいで足す。照合できない駅は落とす。"""
    m = footfall.merge(names[["site_name", "stop_id"]], on="site_name", how="left")
    m = m[m.stop_id.notna()]
    return (m.groupby(["stop_id", "date", "kind", "hour"], as_index=False)["count"].sum()
            .astype({"stop_id": int}))
