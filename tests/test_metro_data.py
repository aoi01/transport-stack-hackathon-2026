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
