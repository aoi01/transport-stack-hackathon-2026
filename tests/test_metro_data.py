"""tsh.metro_data のテスト（DMRC の乗降数の Excel の読み込みと、駅名の照合）。

Excel は DMRC のサンプルと同じ形を架空の値で作る:
  1 行目に表題、2 行目は空、3 行目が見出し。Entry のシートだけ見出しに businessday と lineid が 2 回ある。
  伏せた値は '…'。
"""
from __future__ import annotations

from datetime import datetime

import openpyxl
import pandas as pd
import pytest

from tsh import metro_data as D

HOURS = [f"HR{h}" for h in range(4, 25)]


def _write_footfall(path) -> None:
    wb = openpyxl.Workbook()
    ent = wb.active
    ent.title = "Entry"
    ent.append(["Stationwise Datewise Hourly Entry (February-2024)"])
    ent.append([])
    ent.append(["businessday", "lineid", "businessday", "lineid", "Siteid", "sitename",
                "TransactionType", *HOURS])
    day = datetime(2024, 2, 1)
    ent.append([day, 1, day, 1, 1, "Shahdara", "ENTRY", 0, 151, 397, *([10] * 18)])
    ent.append([day, 1, day, 1, 2, "Welcome", "ENTRY", 0, 4, 13, *(["…"] * 18)])
    ent.append([day, 2, day, 2, 9, "Welcome", "ENTRY", 0, 1, 2, *([0] * 18)])   # 乗り換え駅の別の路線
    ext = wb.create_sheet("Exit")
    ext.append(["Stationwise Datewise Hourly Exit (February-2024)"])
    ext.append([])
    ext.append(["businessday", "lineid", "Siteid", "sitename", "TransactionType", *HOURS])
    ext.append([day, 1, 1, "Shahdara", "EXIT", 0, 2, 134, *([5] * 18)])
    wb.save(path)


def test_read_footfall_long_format(tmp_path):
    p = tmp_path / "footfall.xlsx"
    _write_footfall(p)
    df = D.read_footfall(p)
    assert set(df.columns) >= {"date", "line_id", "site_id", "site_name", "kind", "hour", "count"}
    sh = df[(df.site_name == "Shahdara") & (df.kind == "entry")].set_index("hour")["count"]
    # HRk は k 時〜k+1 時。HR24 は 0 時台（翌日の深夜）
    assert sh[4] == 0 and sh[5] == 151 and sh[6] == 397
    assert sh[0] == 10
    ex = df[(df.site_name == "Shahdara") & (df.kind == "exit")].set_index("hour")["count"]
    assert ex[6] == 134
    assert str(df.date.iloc[0]) == "2024-02-01"


def test_read_footfall_drops_masked_values(tmp_path):
    p = tmp_path / "footfall.xlsx"
    _write_footfall(p)
    df = D.read_footfall(p)
    w = df[(df.site_name == "Welcome") & (df.line_id == 1)]
    assert w.hour.isin([4, 5, 6]).all()
    assert len(w) == 3


def test_read_footfall_missing_sheet_raises(tmp_path):
    p = tmp_path / "bad.xlsx"
    wb = openpyxl.Workbook()
    wb.active.title = "Something"
    wb.save(p)
    with pytest.raises(ValueError, match="Entry"):
        D.read_footfall(p)


GTFS_STOPS = pd.DataFrame({
    "stop_id": [1, 2, 3, 4, 5, 6, 7, 8],
    "stop_name": ["Shahdara", "Seelam Pur", "Netaji Subash Place", "Kashmere Gate",
                  "Noida Sec-18", "Noida Sec-16", "Sikanderpur", "Sikanderpur (Rapid Metro)"],
})


@pytest.mark.parametrize("dmrc, gtfs_id", [
    ("Shahdara", 1),
    ("Seelampur", 2),                 # 語の区切りの違い
    ("Netaji Subhash Place", 3),      # 音写のゆれ（bh/b）
    ("Kashmere Gate Rail", 4),        # DMRC の路線別の呼び名
    ("Noida Sector 18", 5),           # 略語
    ("Sikanderpur", 7),               # 完全一致を優先
])
def test_match_stations(dmrc, gtfs_id):
    m = D.match_stations([dmrc], GTFS_STOPS).set_index("site_name")
    assert m.loc[dmrc, "stop_id"] == gtfs_id


def test_match_stations_refuses_number_mismatch():
    m = D.match_stations(["Noida Sector 17"], GTFS_STOPS).set_index("site_name")
    assert pd.isna(m.loc["Noida Sector 17", "stop_id"])


def test_station_totals_sums_lines_at_interchange(tmp_path):
    p = tmp_path / "footfall.xlsx"
    _write_footfall(p)
    df = D.read_footfall(p)
    names = pd.DataFrame({"site_name": ["Shahdara", "Welcome"], "stop_id": [1, 2], "how": ["exact"] * 2})
    tot = D.station_hourly(df, names)
    w5 = tot[(tot.stop_id == 2) & (tot.kind == "entry") & (tot.hour == 5)]
    assert w5["count"].iloc[0] == 5     # 路線 1 の 4 人 + 路線 2 の 1 人


# ---- 本番の形式（2024-09〜2025-02。Index シートと、月ごとの <月>_entry / <月>_exit シート） ----

HOURS_V2 = [f"HR{h}" for h in range(4, 24)] + ["HR0"]


def _write_footfall_v2(path) -> None:
    wb = openpyxl.Workbook()
    ix = wb.active
    ix.title = "Index"
    ix.append(["linename", "sitename", "station name", "station code"])
    ix.append(["LINE01", "Shaheed Sthal-New Bus Adda", "Shaheed Sthal (New Bus Adda)", "NBAA"])
    ix.append(["LINE08", "Hauz Khas", "Hauz Khas", "HKS-8"])
    for month in ("october_2024", "november_2024"):
        for kind in ("entry", "exit"):
            ws = wb.create_sheet(f"{month}_{kind}")
            ws.append(["businessday", "linename", "sitename", "station name", "station code", *HOURS_V2])
            day = "2024-10-01" if month.startswith("october") else "2024-11-01"
            ws.append([day, "LINE01", "Shaheed Sthal-New Bus Adda", "Shaheed Sthal (New Bus Adda)", "NBAA",
                       0, 80, *([10] * 18), 3])
    wb.save(path)


def test_read_footfall_new_format(tmp_path):
    p = tmp_path / "ff.xlsx"
    _write_footfall_v2(p)
    df = D.read_footfall(p)
    assert set(df.kind) == {"entry", "exit"}
    assert sorted(df.date.astype(str).unique()) == ["2024-10-01", "2024-11-01"]
    one = df[(df.kind == "entry") & (df.date.astype(str) == "2024-10-01")].set_index("hour")["count"]
    assert one[4] == 0 and one[5] == 80 and one[0] == 3      # HR0 は 0 時台
    assert df.site_name.iloc[0] == "Shaheed Sthal (New Bus Adda)"   # 「station name」の列を使う
    assert df.code.iloc[0] == "NBAA"


def test_read_station_index(tmp_path):
    p = tmp_path / "ff.xlsx"
    _write_footfall_v2(p)
    ix = D.read_station_index(p)
    assert dict(zip(ix.code, ix.station_name, strict=True)) == {
        "NBAA": "Shaheed Sthal (New Bus Adda)", "HKS-8": "Hauz Khas"}


@pytest.mark.parametrize("code, name", [
    ("NBAA", "Shaheed Sthal (New Bus Adda)"),
    ("HKS-8", "Hauz Khas"),
    ("HKS", "Hauz Khas"),            # 路線番号の無い書き方 → 同じ略号で始まるもの
    ("IT0", "ITO"),                  # 0 と O の打ち間違い
    ("Sector 55-56", "Sector 55-56"),   # ラピッドメトロは駅名がそのまま
])
def test_code_to_name(code, name):
    index = {"NBAA": "Shaheed Sthal (New Bus Adda)", "HKS-8": "Hauz Khas", "ITO": "ITO"}
    assert D.code_to_name(code, index) == name


def test_read_od_long_and_sums_duplicates(tmp_path):
    p = tmp_path / "od.csv"
    p.write_text("Stn.,A,B,B-8\nA,5,10,2\nB,3,0,0\nB-8,1,0,0\n", encoding="utf-8")
    od = D.read_od(p)
    got = {(r.o_code, r.d_code): r.trips for r in od.itertuples()}
    assert got[("A", "B")] == 10 and got[("A", "B-8")] == 2 and got[("B-8", "A")] == 1
    assert ("B", "B") not in got          # 0 は落とす


def test_match_stations_uses_alias_table():
    stops = pd.DataFrame({"stop_id": [1, 2], "stop_name": ["Huda City Centre", "Sector 55-56 (Rapid Metro)"]})
    m = D.match_stations(["Millennium City Centre Gurugram", "Sector 55-56"], stops).set_index("site_name")
    assert m.loc["Millennium City Centre Gurugram", "stop_id"] == 1
    assert m.loc["Sector 55-56", "stop_id"] == 2
    assert set(m.how) == {"alias"}
