# 問題4 決勝の発表（7 分 + 質疑 3 分）の骨組み

> **この版は一方通行の道を車道 6 m で通れるとした場合（メンター未確認）。確認が取れなければ feat/p4-final が本番。**

- 決勝: 12/11、上位 5 チームが 17:10 JST から発表（約 7 分 + 質疑 3 分）。審査員は Priyadarshi（BCG MD）、Sreenivas Bandari（ONDC）、Pravesh Biyani 教授（IIIT Delhi）。
- 要項の審査基準: **Coverage achieved while meeting every operating constraint**（すべての運行の条件を守ったうえで、どれだけカバーしたか）。
- 話の筋: **「条件を 1 つも破らずに、どこまでカバーできるか」を、証明された最適解で答え、そのうえでカバーを 0.25% だけ譲って利用者を 21% 増やした。** 1 枚のスライドで大きく見せる数字は 1 つだけにする。
- 7 分は英語でおよそ 900 語（1 分 130 語）。
- 数字は 2026-12-08 の統合後の計画を一方通行 6 m の道で作り直したもの（91 路線・54 駅、候補 a80 + b + c + d、路線ごとの所要時間、上り・下りまとめたコピー判定、路線はカバーの最大 C* = 790,980 の 99.75% 以上で利用者が最大の組、台数は推定利用者で配る、一方通行の道は車道 6 m で可）。出典は `results/p4/feeder_summary.json`, `compare.csv`, `sensitivity/`, `induced/`, `overlap/`, `tradeoff/`, `stress/`。
- 仮定（航続距離・充電器・歩く距離など）について、発表では **"fair assumptions"** とだけ言う。ただし **一方通行の道を車道 6 m で可とする仮定はメンターに確認できていない**。この版の数字はすべてこの仮定のもの（使ってよい道が 41.4 km 増え、新しくカバーする人は 741,016 → 789,037 人）。確認が取れなければ feat/p4-final（一方通行も 12 m、741,016 人・利用者 24,868 人）の数字で発表する。この版で発表するなら、スライド 3 でこの仮定をはっきり言う。

---

## スライドごとの構成

| # | 時間 | タイトル | 画面に出すもの | 伝えること |
|---|---|---|---|---|
| 1 | 0:00–0:30 | Feeder buses that obey every rule | 地図（91 路線を色分け）と、大きく **789,037 people** | 結論を先に |
| 2 | 0:30–1:10 | The gap: 5.86 M people, no bus stop within 400 m | 地下鉄の駅と、バス停の無い地域の濃淡 | 何が問題か |
| 3 | 1:10–2:10 | Constraints first, then coverage | 4 つの条件（道幅・一方通行・7 km・航続距離）と、使ってよい道 4,524 km の地図（うち一方通行を車道 6 m で可にして増えた 41.4 km は色を変える） | 条件を先に固めた。一方通行 6 m の仮定はここで言う |
| 4 | 2:10–3:10 | Proven optimal coverage — then the most riders | カバーと利用者の曲線（`docs/img/p4_tradeoff.png`）。カバー最大の端から 0.25% 譲った点に星。「−0.25% coverage, +21% riders」。比較の棒（放射状 −50%、以前の貪欲法 −9%）は小さく | 選び方が最適で、しかも利用者を見ている |
| 5 | 3:10–4:00 | Buses where the riders are | N_r ∝ √(d_r C_r)。乗る人の平均の待ち 3.8 分（均等に配ると 6.5 分、人口で配ると 5.0 分）。310 台は全路線 20 分間隔の最低限（カバーのため 6 割）、190 台が利用者に合わせる（4 割） | 本数の配分と効率 |
| 6 | 4:00–4:45 | Every bus finishes the day | 1 台の 1 日の電池の残り。500 台すべて 100 km 以内、最も少ない残り 27.5 km。充電器 116 台（1 駅 4 台まで）。夏の最悪（1.2 kWh/km）は 150 kW の充電器で全バスが収まる | 電気バスとして動く |
| 7 | 4:45–5:35 | Not a copy of today's buses | 既存の 1 系統との重なり最大 69.8%（ルール 70%、上り・下り合わせて）。29.5% は今バスの無い道。バス停 400 m 間隔で、今のバス停の隙間を埋めて駅につなぐ | 要項「既存路線をなぞらない」 |
| 8 | 5:35–6:20 | Riders, today and tomorrow | 1 日 27,622 人（既存の地下鉄利用者 12,953 + フィーダーで生まれる 14,669、幅 17,639–43,765）、1 台 55.2 人。満員の便は無し（最大 37%） | 需要と、増える需要 |
| 9 | 6:20–7:00 | Checked, and rerunnable | 4 つの確認（最適性・衛星写真・前提を変えた確認・重なり）と、コマンド 1 行、デモの URL / QR | 検証と再現性 |

予備スライド（質疑用）: 衛星写真の道幅の表 / 感度分析の表 / 時間帯ごとの所要時間 / 充電の時刻表 / 駅を選ばなかった理由 / 待ち時間 3 通りの表 / カバーと利用者の曲線の 4 点の比較（`docs/p4_tradeoff.md`）/ 電気バスの厳しい条件の表（電費 1.0〜1.3、所要時間 1.2 倍、充電器 150 kW）。

---

## 台本（英語）

### 1. Feeder buses that obey every rule（30 秒）
"Delhi's metro is fast — once you reach it. We designed feeder routes for 500 electric buses that break none of the operating rules. With them, **789,037 people who today have no bus stop within 400 metres** get one, linked to a metro station. Here is how, and how we know it holds up."

### 2. The gap（40 秒）
"Inside Delhi, 5.86 million people live more than 400 metres from any bus stop. Many are near enough to a metro station to use it, but too far to walk. That is the first-and-last-mile gap. Our job: close as much of it as we can with 500 buses."

### 3. Constraints first（60 秒）
"We started from the rules, not from the map. A road counts only if a 12-metre bus really fits: measured road widths first, then PWD records, roads where buses already run, and OpenStreetMap. On a one-way street a bus runs one way only, so there we ask for six metres of carriageway instead of twelve — an assumption we are still confirming. That leaves 4,524 km of road. On it, every route is at most 7 km each way, follows one-way streets legally, and runs at least every 20 minutes all day. Trip times come from bus GPS on the very roads each route uses, by hour and direction, with slack for a slow day — so a route is planned at its 6 pm time on a bad weekday, not its noon time."

### 4. Proven optimal coverage — then the most riders（60 秒）
"Which routes? Adding the best route one at a time is the usual approach, but it wastes buses on overlap. We wrote it as an integer programme over 5,109 candidate routes, including detours through dense neighbourhoods: maximise the people covered, each person counted once, within the bus budget and at most three routes per station. The solver proves the optimum. Radial routes cover 50% fewer people, our own earlier greedy method 9% fewer. Then we asked Jarrett Walker's question — coverage or ridership? — and traced the whole trade-off curve. Near maximum coverage it is almost vertical: giving up just a quarter of one percent of coverage buys 21% more riders. So our rule is: keep 99.75% of the best coverage, and within that, pick the routes people will actually ride."

### 5. Buses where the riders are（50 秒）
"How many buses per route? Minimising riders' total waiting for a fixed fleet gives the square-root rule: buses proportional to the square root of riders times trip time. 310 buses are the floor — every route every 20 minutes all day. The other 190 follow the riders. A rider waits 3.8 minutes on average; equal buses per route would mean six and a half. Quiet routes run at the floor, and no bus is ever more than 37% full."

### 6. Every bus finishes the day（45 秒）
"These are electric buses, so we simulated every bus through the day: trips, 5-minute layovers on 120-kilowatt chargers at the station end, and depot runs. With a 100-kilometre range — the cautious end of our fair assumptions — all 500 buses finish the day, the tightest with 27.5 km left, using 116 chargers, never more than four per station. On a hot, full summer day at 1.2 kilowatt-hours per kilometre, 150-kilowatt chargers keep every bus in range."

### 7. Not a copy of today's buses（50 秒）
"The brief says: don't copy existing services. No feeder shares more than 70% of its path with any existing bus line, counting both directions — the closest is 69.8%. Yes, we share roads with buses — those are the roads we know a bus fits — but almost 30% of our kilometres run where no bus runs today. What we add are stops every 400 metres that fill the gaps, and a direct link to the metro."

### 8. Riders（45 秒）
"Who rides? Today's metro users who live beyond walking distance: about 13,000 a day. Then new metro trips, because the station is effectively closer. We fitted how metro use falls with distance on Delhi's own data, and used UK transport appraisal weights for walking and waiting: about 14,700 more a day, with a range. In total roughly 27,600 riders a day, 55 per bus."

### 9. Checked, and rerunnable（40 秒）
"We checked roads on satellite images, compared with the proven optimum, and reran the plan with every assumption changed: range, charger power, walking distance, fleet size. It holds — except with 60-kilowatt chargers, which we flag. One command rebuilds routes, timetable, charging and the constraint check for any list of stations. Thank you."

---

## 想定される質問と答え（英語、短く）

| 質問 | 答えの要点 |
|---|---|
| Why only 13.5% of the unserved? | 500 buses, a 20-minute floor on every route, and roads a 12 m bus fits. The ILP proves at most 790,980 is possible under these rules; we keep 99.75% of that and pick the routes with more riders. 600 buses give only +5.3%; a 300 m walk standard would count 1.11 M. |
| Why not the maximum coverage? | The trade-off curve is almost vertical there: giving up the last 1,943 people (0.25%) buys 21% more riders (27,622 vs 22,881 a day). The rule is general — any station list, one parameter (0.25%). |
| One-way streets at 6 m — is that allowed? | Not yet confirmed. A bus needs about 6 m per direction, and on a one-way street it runs one way only. It adds 41.4 km of road, mostly one carriageway of divided roads, judged from OSM lane counts. Without it (12 m everywhere): 741,016 people and 24,868 riders a day — same method, same rules. |
| Are the roads really wide enough? | Satellite check of 102 points; we tightened the rules where roads were narrow (no GPS evidence on residential streets, PWD minor roads only if ≥ 30 m right-of-way). Remaining risk: some narrow spots even on roads DTC buses use today, and the check was made on an earlier version of the routes (to be redone on the final ones, first on the 41.4 km of one-way streets this version adds). |
| 27,600 riders for 500 buses is low. | Feeders serve the edge of the network, by design. Most buses on quiet routes are the 20-minute minimum service; above the floor buses follow riders. The new-trip estimate has a range of 4,700–30,800. |
| Your waiting time weighted by population is longer. | Yes: 5.7 vs 5.0 min if weighted by population. We weight by riders because the square-root rule minimises riders' waiting; we report all three measures. |
| Why trust the induced-demand number? | Distance decay fitted on 182 Delhi stations (λ ≈ 700 m, bootstrap 431–1,238 m); weights from UK DfT TAG M3.2. We give low / central / high. Fares and ramp-up time are not modelled. |
| Don't you copy existing routes? | Max 69.8% with any one line, both directions. The stricter rule cost 2.0% coverage — we chose it. |
| Why 100 km / 120 kW / 400 m? | Fair assumptions. Range 80–160 km all feasible (tightest 7.5 km left at 80 km); 60 kW chargers fail — flagged. |
| A hot, full summer day? | Timetable fixed: every bus stays in range up to 1.09 kWh/km (we plan at 1.0; Indore measured 0.85); at 1.1 one bus falls short, and resting buses in a quiet period fixes it. At 1.2 kWh/km 10 buses fall short — with 150 kW chargers all fit (15 km left, 114 chargers); at 1.3 kWh/km and 150 kW, 3 buses on one route fall short, and resting buses in a quiet period fixes it. |
| Chargers and depots? | Station end, at most 4 per station, 116 in total; nearest of 96 DTC depots for night charging. |
| Other stations? | Station list is an input; one command reruns everything. |

## 決勝までに用意するもの
- [ ] 9 枚のスライド（地図は docs/p4 のデモのスクリーンショット）
- [ ] 通しで 7 分を測る（2 回）
- [ ] 予備スライド
- [ ] デモ動画（提出用）
