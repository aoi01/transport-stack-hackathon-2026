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


def _sheet_rows(ws) -> tuple[list[str], list[tuple]]:
    rows = list(ws.iter_rows(values_only=True))
    for i, r in enumerate(rows):
        cells = [str(c).strip().lower() if c is not None else "" for c in r]
        if "sitename" in cells:
            return [str(c).strip() if c is not None else "" for c in r], rows[i + 1:]
    raise ValueError(f"シート {ws.title} に見出し（sitename）が無い")


def _sheet_long(ws, kind: str) -> pd.DataFrame:
    header, body = _sheet_rows(ws)
    low = [h.lower() for h in header]
    # 見出しが 2 回あるときは後ろ（Siteid の直前）を使う
    pos = {name: max(i for i, h in enumerate(low) if h == name)
           for name in ("businessday", "lineid", "siteid", "sitename")}
    hours = [(i, int(HOUR_COL.match(h).group(1))) for i, h in enumerate(header) if HOUR_COL.match(h)]
    recs = []
    for r in body:
        name = r[pos["sitename"]] if pos["sitename"] < len(r) else None
        if not isinstance(name, str) or not name.strip() or name.strip() == "…":
            continue
        day = pd.to_datetime(r[pos["businessday"]], errors="coerce")
        if pd.isna(day):
            continue
        for i, h in hours:
            v = r[i] if i < len(r) else None
            if isinstance(v, (int, float)) and not isinstance(v, bool):
                recs.append((day.date(), r[pos["lineid"]], r[pos["siteid"]], name.strip(), kind, h % 24, float(v)))
    return pd.DataFrame(recs, columns=["date", "line_id", "site_id", "site_name", "kind", "hour", "count"])


def read_footfall(path: Path | str) -> pd.DataFrame:
    """Hourly Footfall の Excel を縦長の表（日、路線、駅、入場/出場、時、人数）にする。"""
    wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    try:
        names = {ws.title.strip().lower(): ws for ws in wb.worksheets}
        missing = [s for s in ("entry", "exit") if s not in names]
        if missing:
            raise ValueError(f"{path} に Entry と Exit のシートが要る（無い: {missing}）")
        return pd.concat([_sheet_long(names["entry"], "entry"), _sheet_long(names["exit"], "exit")],
                         ignore_index=True)
    finally:
        wb.close()


def _clean(name: str) -> str:
    return DMRC_SUFFIX.sub("", str(name).strip())


def _match_one(name: str, cands: list[tuple[int, str, dict]]) -> tuple[object, str, float]:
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
