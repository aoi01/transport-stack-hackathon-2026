"""問題4: 今回の方法を、単純な方法と比べる（python -m tsh.p4_compare → results/p4/compare.{json,csv}）。

どれも同じ 500 台・同じ制約（7 km、片側 6 m の道（一方通行の道は車道 6 m）、既存の 1 系統をなぞらない、
30 分間隔（この版。main の前の本番は 20 分）、航続距離）。
比べるもの: 新しくバスが使えるようになる人（今は 400 m 以内にバス停の無い人）と、平均の待ち時間（人口ベースの需要・
推定利用者・新しくカバーする人のそれぞれで重みをつけた 3 通り）。

  ours                 駅は不足の度合い（候補すべて）、候補は a80 + b + c + d、路線はカバーの最大の 99.75% 以上で
                       推定利用者が最大の組（2 段の整数計画）、台数は平方根の法則、循環あり
  max_coverage_only    前の版の路線の選び方（新しくカバーする人の最大だけ）
  no_extra_candidates  前の候補（行き先 40 か所への最短の往復と少しの循環だけ。本番は a80 + b + c + d）
  no_route_speed       前の所要時間（駅まわりの平均の速さ。本番は路線が通る道の GPS の速さ・向き・遅い日の余裕）
  previous_main        main fa1a34d の計画（上の 3 つの改善をすべて外す）
  no_oneway_6m         今までの道の判定（一方通行の道にも両方向の道と同じ「片側 6 m」を求める。この版の本番は
                       一方通行は車道 6 m でよい、とする。docs/p4_oneway_experiment.md）
  gap_62 / demand_62   駅を不足の度合いの順 / 需要だけの順に 62 駅にそろえる（駅の選び方の効果）
  radial               行き先を人口を見ずに 6 方向の最も遠い交差点にする（路線の選び方の効果）
  equal_fleet          台数をどの路線にも同じにする（平方根の法則の効果）
  no_loops             循環の路線を使わない
  ignore_operations    前の版（一方通行を無視・駅の充電器に上限なし・車庫との回送なし）
  copy_per_direction   前のコピーの判定（既存の路線の上り・下りを別に数えて 70%）
  fleet_by_population  前の台数の配り方（需要を人口ベース α = 15% に。本番は推定利用者）
"""
from __future__ import annotations

import json
import sys

import pandas as pd

from . import p4_plan as P

VARIANTS = [
    P.Strategy(name="ours"),
    # 前の本番の選び方: 新しくカバーする人の最大だけ（2 段目の利用者の最大化なし。docs/p4_tradeoff.md）
    P.Strategy(name="max_coverage_only", coverage_slack=0.0),
    # 前の候補（行き先 40・経由地なし・人の多い道なし・循環 12 / 60 組。docs/p4_candidates.md）
    P.Strategy(name="no_extra_candidates", **P.CANDIDATES_OFF),
    # 前の所要時間（駅まわりの平均の速さ、遅い日の余裕なし。docs/p4_route_speed.md）
    P.Strategy(name="no_route_speed", **P.ROUTE_SPEED_OFF),
    # main（fa1a34d）の計画: 前の候補・前の所要時間・カバーの最大だけ（3 つの改善をすべて外す）
    P.Strategy(name="previous_main", coverage_slack=0.0, **P.CANDIDATES_OFF, **P.ROUTE_SPEED_OFF),
    # 今までの道の判定（一方通行にも車道 12 m 相当を求める）。この版の本番との差 = 一方通行 6 m の効果
    P.Strategy(name="no_oneway_6m", oneway_6m=False),
    P.Strategy(name="greedy_two_stage", select="greedy"),   # 前の選び方（駅ごとに 3 本へ絞ってから比の貪欲法）
    P.Strategy(name="gap_62", n_stations=62),
    P.Strategy(name="demand_62", station_rule="demand", n_stations=62),
    P.Strategy(name="radial", target_rule="radial", loops=False),
    P.Strategy(name="equal_fleet", fleet_rule="equal"),
    P.Strategy(name="no_loops", loops=False),
    # 前の版: 一方通行を無視し、駅の充電器に上限なし、車庫との回送なし（docs/p4_operations.md）
    P.Strategy(name="ignore_operations", oneway=False, charger_cap=None, depot=False),
    # 前のコピーの判定: 上り・下りを別の路線として数える（docs/p4_overlap.md）
    P.Strategy(name="copy_per_direction", copy_merge_directions=False),
    # 前の台数の配り方: 需要を人口ベース（α = 15%）にする（本番は推定利用者。docs/p4_induced_demand.md）
    P.Strategy(name="fleet_by_population", fleet_demand="population"),
]


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    # python -m tsh.p4_compare [案の名前 ...] で一部の案だけ回す（ours は必ず入れる。比べる基準なので）
    names = set(sys.argv[1:])
    unknown = names - {s.name for s in VARIANTS}
    if unknown:
        raise SystemExit(f"知らない案: {sorted(unknown)}")
    picked = [s for s in VARIANTS if not names or s.name == "ours" or s.name in names]
    rows = {}
    for flag in (True, False):          # 道の網（Strategy.oneway_6m）ごとに Context を 1 回だけ作る
        todo = [s for s in picked if s.oneway_6m == flag]
        if not todo:
            continue
        ctx = P.load_context(oneway_6m=flag)
        for s in todo:
            m = P.metrics(ctx, P.build(ctx, s))
            rows[s.name] = m
            print(json.dumps(m, ensure_ascii=False), flush=True)
        del ctx
    df = pd.DataFrame([rows[s.name] for s in picked])
    base = df.set_index("strategy").loc["ours"]
    df["newly_served_vs_ours_%"] = (df.people_newly_served / base.people_newly_served * 100 - 100).round(1)
    df["wait_vs_ours_%"] = (df.mean_wait_min / base.mean_wait_min * 100 - 100).round(1)
    P.RESULTS.mkdir(parents=True, exist_ok=True)
    df.drop(columns=["fleet_iterations"], errors="ignore").to_csv(P.RESULTS / "compare.csv", index=False)
    (P.RESULTS / "compare.json").write_text(df.to_json(orient="records", force_ascii=False, indent=1),
                                            encoding="utf-8")
    print(df[["strategy", "stations_with_routes", "routes", "people_newly_served", "newly_served_vs_ours_%",
              "mean_wait_min", "wait_vs_ours_%", "mean_wait_riders_min", "mean_wait_newly_served_min",
              "riders_daily_total_mid", "all_range_ok", "route_km_driven_against_oneway_%",
              "chargers_total", "chargers_max_per_station", "min_km_left_incl_depot"]].to_string(index=False))


if __name__ == "__main__":
    main()
