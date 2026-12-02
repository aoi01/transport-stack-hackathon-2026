"""docs/p5_root_cause_ja.md の直しの前後を、同じ検証で測って並べる。

前（BEFORE）: 直す前のコード（コミット 8b42c9e）で作った出力。git worktree で作り、TSH_PROCESSED / TSH_RESULTS で
  別の場所に書いたものを、環境変数 P5_BEFORE_ROOT で指す（その下の data/processed_before と results_before）。
後（AFTER）: このブランチのコードで作った出力（data/processed_after、data/processed_v2/p5、results_after）。

どちらも学習 10/18〜24・検証 10/25〜31（TSH_TRAIN=2026-10-18:2026-10-24、Phase 2 の 14 日の設定）。

測るもの:
  メトロ
    - 出口を使わずに駅 × 時台の出口を当てたときの誤差（OD の時間帯の欠けの大きさ）。前は期間 9〜2 月・時間帯なし、
      後は期間 9〜11 月・折り返しの事前分布。期間だけ変えた値も出す
    - 定員を超えるマスの数（中心）、混み具合の最大（全体・Green・Violet・Blue）
    - Adarsh Nagar・Sarojini Nagar を含む区間の直線距離（座標の直し）
  バス
    - 前の週の推定で次の週を当てる誤差（tsh.validate_p2.stability。券 5 枚以上のマスの中央値。頭打ちの前の値）
    - Poisson 逸脱度（前の週の 1 便あたりの券 × 次の週の便数で、次の週の券の人数を当てる。1 マスあたりの平均）
    - 平日のマスで 10 人未満の便の割合（便の数で重み）、上限で頭打ちのマスの割合
    - 上位の表: 上限に張り付いた件数、前後で重なる路線
    - 便数の数え方（始発の時刻 / 区間の通過）を、中央値と逸脱度のどちらで選ぶと何になるか

使い方: PYTHONPATH=src P5_BEFORE_ROOT=<worktree> TSH_TRAIN=2026-10-18:2026-10-24 \
        python experiments/p5_root_cause/verify.py → experiments/p5_root_cause/verify_before_after.json
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import numpy as np
import pandas as pd

from tsh import common as C
from tsh import crowding as K
from tsh import metro as M
from tsh import metro_estimate as E
from tsh import validate_p2 as V

HERE = Path(__file__).resolve().parent
BEFORE = Path(os.environ["P5_BEFORE_ROOT"])
ROOT = C.ROOT


def poisson_deviance(y: np.ndarray, mu: np.ndarray) -> float:
    """1 マスあたりの平均の Poisson 逸脱度 2·[y·log(y/μ) − (y − μ)]。"""
    y = np.asarray(y, float)
    mu = np.clip(np.asarray(mu, float), 1e-9, None)
    term = np.where(y > 0, y * np.log(np.where(y > 0, y, 1.0) / mu), 0.0)
    return float(np.mean(2 * (term - (y - mu))))


def bus_metrics(proc: Path, halves: pd.DataFrame) -> dict:
    tr = pd.read_parquet(proc / "train" / "crowding.parquet")
    te = pd.read_parquet(proc / "test" / "crowding.parquet")
    st = V.stability(tr, te, halves)
    k = ["route_id", "seq", "day_type", "hr"]
    m = tr[k + ["sample_per_trip"]].merge(te[k + ["pax", "trips_total", "n_tickets"]], on=k)
    m5 = m[m.n_tickets >= 5]
    wk = tr[tr.day_type == "weekday"]      # 学習の週（前後と場合分けで同じ期間）
    w = wk.trips_total
    return {
        "stability_median_uncapped_%": {c: st[c]["median_abs_rel_err_uncapped_%"] for c in ("高", "中", "低", "全体")
                                        if c in st},
        "stability_median_capped_%": {c: st[c]["median_abs_rel_err_%"] for c in ("高", "中", "全体") if c in st},
        "noise_floor_%": {c: st[c].get("noise_floor_%") for c in ("高", "中", "全体") if c in st},
        "cells_compared": st["全体"]["cells"],
        "poisson_deviance_per_cell": round(poisson_deviance(m5.pax, m5.sample_per_trip * m5.trips_total), 4),
        "poisson_deviance_cells": int(len(m5)),
        "weekday_share_under_10_people_%": round(float((w * (wk.load_raw < 10)).sum() / w.sum() * 100), 1),
        "weekday_capped_cells_%": round(float(wk.capped.mean() * 100), 2),
        "weekday_timetable_denominator_cells_%": round(float((wk.trips_src == "時刻表").mean() * 100), 1),
    }


def metro_metrics(seg_path: Path) -> dict:
    x = pd.read_parquet(seg_path)
    over = x.load_per_vehicle > x.capacity
    by_line = x.groupby("line").fullness.max().round(3)
    return {
        "over_capacity_cells_central": int(over.sum()),
        "over_capacity_cells_by_line": x[over].line.value_counts().to_dict(),
        "max_fullness": round(float(x.fullness.max()), 3),
        "max_fullness_by_line": {k: float(by_line[k]) for k in ("GREEN", "VIOLET", "BLUE", "YELLOW", "RED")
                                 if k in by_line},
        "crowded_share_%": round(float((x.level == "crowded").mean() * 100), 2),
        "has_ranges": bool((x.load_high != x.load_low).any()) if "load_high" in x else False,
    }


def metro_prior() -> dict:
    gtfs = M.load_gtfs()
    net = M.Network.from_gtfs(gtfs, walk_links=M.WALK_LINKS, service_fixes=M.SERVICE_FIXES, alternatives=1)
    ff, od, _ = E.load_inputs(gtfs)
    st = net.stations
    seed = E.seed_matrix(od, st)
    out = {}
    for name, period, mirror in (("before: 9〜2 月・時間帯なし", None, False),
                                 ("9〜11 月・時間帯なし（期間だけ変えた値）", E.PERIOD, False),
                                 ("after: 9〜11 月・折り返し 14.25 時", E.PERIOD, True)):
        ent, ext = E.weekday_margins(E.in_period(ff, period), st)
        out[name] = E.prior_exit_error(seed, ent, ext, st, E.mirror_shape(ent) if mirror else None)
    return out


def segment_lengths() -> dict:
    raw = {n: pd.read_csv(M.METRO_GTFS / f"{n}.txt") for n in ("stops", "routes", "trips", "stop_times")}
    edges = M.build_edges(raw, "weekday", M.SERVICE_FIXES)
    ids = raw["stops"].set_index("stop_name").stop_id
    names = dict(zip(raw["stops"].stop_id, raw["stops"].stop_name, strict=True))
    targets = {int(ids[n]) for n in M.STOP_COORD_FIXES}
    e = edges[edges.from_stop.isin(targets) | edges.to_stop.isin(targets)]
    e = e[e.from_stop < e.to_stop]
    before = M.segment_length_m(raw["stops"], e)
    after = M.segment_length_m(M.fix_stop_coords(raw["stops"]), e)
    return {f"{r.line} {names[r.from_stop]}–{names[r.to_stop]}": {"before_m": round(float(b)), "after_m": round(float(a))}
            for r, b, a in zip(e.itertuples(), before, after, strict=True)}


def top_table(path: Path) -> pd.DataFrame:
    return pd.read_csv(path) if path.exists() else pd.DataFrame()


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    tk = K.build_tickets()
    halves = V.split_half(tk, C.TEST_DAYS)
    res: dict = {"train_days": f"{C.TRAIN_DAYS[0]}〜{C.TRAIN_DAYS[-1]}",
                 "test_days": f"{C.TEST_DAYS[0]}〜{C.TEST_DAYS[-1]}"}
    res["bus"] = {"before": bus_metrics(BEFORE / "data/processed_before", halves),
                  "after": bus_metrics(ROOT / "data/processed_after", halves)}
    seg_dir = ROOT / "data/processed_after_seg"
    if (seg_dir / "test").exists():
        start = res["bus"]["after"]
        seg = bus_metrics(seg_dir, halves)
        res["bus"]["method_choice"] = {
            "start": {"median_全体_%": start["stability_median_uncapped_%"]["全体"],
                      "deviance": start["poisson_deviance_per_cell"]},
            "segment": {"median_全体_%": seg["stability_median_uncapped_%"]["全体"],
                        "deviance": seg["poisson_deviance_per_cell"]},
        }
        mc = res["bus"]["method_choice"]
        mc["chosen_by_median"] = min(("start", "segment"), key=lambda k: mc[k]["median_全体_%"])
        mc["chosen_by_deviance"] = min(("start", "segment"), key=lambda k: mc[k]["deviance"])
    # 直しを 1 つずつ外した場合（学習・検証の週だけ作り直した）
    abl = {"販売経路の障害の補修を外す": "processed_abl_norepair", "券の時台を購入の時刻に戻す": "processed_abl_purchase",
           "分母を以前の混ぜ方（時刻表）に戻す": "processed_abl_mixed"}
    res["bus"]["ablation"] = {k: bus_metrics(ROOT / "data" / v, halves) for k, v in abl.items()
                              if (ROOT / "data" / v / "test").exists()}
    tb = top_table(BEFORE / "results_before/p5_bus_top_segments_weekday.csv")
    ta = top_table(ROOT / "results_after/p5_bus_top_segments_weekday.csv")
    if len(tb) and len(ta):
        kb = set(zip(tb.line.astype(str), tb.direction))
        ka = set(zip(ta.line.astype(str), ta.direction))
        res["bus"]["top20"] = {"before_capped": int(tb.capped.sum()), "after_capped": int(ta.capped.sum()),
                               "overlap_routes": len(kb & ka), "rows": [len(tb), len(ta)]}
        rb = top_table(ROOT / "results_after/p5_bus_robust_over_capacity.csv")
        if len(rb):
            kr = set(zip(rb.line.astype(str), rb.direction, rb.hour, strict=True))
            res["bus"]["top20"]["after_rows_robust"] = int(sum(
                (str(a), b, int(c)) in kr for a, b, c in zip(ta.line, ta.direction, ta.hour, strict=True)))
    res["metro"] = {
        "prior_exit_error": metro_prior(),
        "before": metro_metrics(BEFORE / "data/processed_before/p5/metro_segments.parquet"),
        "after": metro_metrics(ROOT / "data/processed_v2/p5/metro_segments.parquet"),
        "segment_length_coord_fix": segment_lengths(),
    }
    (HERE / "verify_before_after.json").write_text(json.dumps(res, ensure_ascii=False, indent=1, default=str),
                                                   encoding="utf-8")
    print(json.dumps(res, ensure_ascii=False, indent=1, default=str))


if __name__ == "__main__":
    main()
