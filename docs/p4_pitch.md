# 問題4 決勝の発表（7 分 + 質疑 3 分）の骨組み

- 決勝: 12/11、上位 5 チームが 17:10 JST から発表（約 7 分 + 質疑 3 分）。審査員は Priyadarshi（BCG MD）、Sreenivas Bandari（ONDC）、Pravesh Biyani 教授（IIIT Delhi）。
- 要項の審査基準: **Coverage achieved while meeting every operating constraint**（すべての運行の条件を守ったうえで、どれだけカバーしたか）。
- 話の筋: **「条件を 1 つも破らずに、どこまでカバーできるか」を、証明された最適解で答えた。** 1 枚のスライドで大きく見せる数字は 1 つだけにする。
- 7 分は英語でおよそ 900 語（1 分 130 語）。
- 数字は main に入る計画（90 路線・55 駅、上り・下りまとめたコピー判定、台数は推定利用者で配る、所要時間は路線が通る道の GPS の速さ（時間・向きごと、遅い日の余裕つき））のもの。出典は `results/p4/feeder_summary.json`, `compare.csv`, `sensitivity/`, `induced/`, `overlap/`。

---

## スライドごとの構成

| # | 時間 | タイトル | 画面に出すもの | 伝えること |
|---|---|---|---|---|
| 1 | 0:00–0:30 | Feeder buses that obey every rule | 地図（90 路線を色分け）と、大きく **724,832 people** | 結論を先に |
| 2 | 0:30–1:10 | The gap: 5.86 M people, no bus stop within 400 m | 地下鉄の駅と、バス停の無い地域の濃淡 | 何が問題か |
| 3 | 1:10–2:10 | Constraints first, then coverage | 4 つの条件（道幅・一方通行・7 km・航続距離）と、使ってよい道 4,483 km の地図 | 条件を先に固めた |
| 4 | 2:10–3:10 | Proven optimal, not just greedy | 整数計画の式 1 行と、比較の棒（放射状 −42%、以前の貪欲法 −9%） | 選び方が最適だという証拠 |
| 5 | 3:10–4:00 | Buses where the riders are | N_r ∝ √(d_r C_r)。乗る人の平均の待ち 3.8 分（均等に配ると 6.4 分、人口で配ると 5.0 分）。312 台は全路線 20 分間隔の最低限、188 台が利用者に合わせる | 本数の配分と効率 |
| 6 | 4:00–4:45 | Every bus finishes the day | 1 台の 1 日の電池の残り。500 台すべて 100 km 以内、最も少ない残り 27.5 km。充電器 120 台（1 駅 4 台まで） | 電気バスとして動く |
| 7 | 4:45–5:35 | Not a copy of today's buses | 既存の 1 系統との重なり最大 69.8%（ルール 70%、上り・下り合わせて）。28% は今バスの無い道。バス停 400 m 間隔で、今のバス停の隙間を埋めて駅につなぐ | 要項「既存路線をなぞらない」 |
| 8 | 5:35–6:20 | Riders, today and tomorrow | 1 日 20,782 人（既存の地下鉄利用者 9,198 + フィーダーで生まれる 11,584、幅 13,094–33,980）、1 台 41.6 人。満員の便は無し（最大 33%） | 需要と、増える需要 |
| 9 | 6:20–7:00 | Checked, and rerunnable | 4 つの確認（最適性・衛星写真・前提を変えた確認・重なり）と、コマンド 1 行、デモの URL / QR | 検証と再現性 |

予備スライド（質疑用）: 衛星写真の道幅の表 / 感度分析の表 / 時間帯ごとの所要時間（路線ごとの GPS の速さ、遅い日の余裕） / 充電の時刻表 / 駅を選ばなかった理由 / 待ち時間 3 通りの表。

---

## 台本（英語）

### 1. Feeder buses that obey every rule（30 秒）
"Delhi's metro is fast — once you reach it. We designed feeder routes for 500 electric buses that break none of the operating rules. With them, **724,832 people who today have no bus stop within 400 metres** get one, linked to a metro station. Here is how, and how we know it holds up."

### 2. The gap（40 秒）
"Inside Delhi, 5.86 million people live more than 400 metres from any bus stop. Many are near enough to a metro station to use it, but too far to walk. That is the first-and-last-mile gap. Our job: close as much of it as we can with 500 buses."

### 3. Constraints first（60 秒）
"We started from the rules, not from the map. A road counts only if a 12-metre bus really fits: measured road widths first, then PWD records, roads where buses already run, and OpenStreetMap. That leaves 4,483 km of road. On it, every route is at most 7 km each way, follows one-way streets legally, and runs at least every 20 minutes all day. Trip times come from bus GPS on the very roads each route uses, by hour and direction, with slack for a slow day — so a route is planned at its 6 pm time on a bad weekday, not its noon time."

### 4. Proven optimal（60 秒）
"Which routes? Adding the best route one at a time is the usual approach, but it wastes buses on overlap. We wrote it as an integer programme: maximise the people covered, each person counted once, within the bus budget and at most three routes per station. The solver proves the answer optimal. On the same 500 buses, radial routes cover 42% fewer people, and our own earlier greedy method 9% fewer."

### 5. Buses where the riders are（50 秒）
"How many buses per route? Minimising riders' total waiting for a fixed fleet gives the square-root rule: buses proportional to the square root of riders times trip time. 312 buses are the floor — every route every 20 minutes all day. The other 188 follow the riders. A rider waits 3.8 minutes on average; equal buses per route would mean 6.4 minutes. Quiet routes run at the floor, and no bus is ever more than a third full."

### 6. Every bus finishes the day（45 秒）
"These are electric buses, so we simulated every bus through the day: trips, 5-minute layovers on 120-kilowatt chargers at the station end, and depot runs. With a 100-kilometre range — the cautious end of what the mentors confirmed — all 500 buses finish the day, the tightest with 27.5 km left, using 120 chargers, never more than four per station."

### 7. Not a copy of today's buses（50 秒）
"The brief says: don't copy existing services. No feeder shares more than 70% of its path with any existing bus line, counting both directions — the closest is 69.8%. Yes, we share roads with buses — those are the roads we know a bus fits — but 28% of our kilometres run where no bus runs today. What we add are stops every 400 metres that fill the gaps, and a direct link to the metro."

### 8. Riders（45 秒）
"Who rides? Today's metro users who live beyond walking distance: about 9,200 a day. Then new metro trips, because the station is effectively closer. We fitted how metro use falls with distance on Delhi's own data, and used UK transport appraisal weights for walking and waiting: about 11,600 more a day, with a range. In total roughly 21,000 riders a day, 42 per bus."

### 9. Checked, and rerunnable（40 秒）
"We checked roads on satellite images, compared with the proven optimum, and reran the plan with every assumption changed: range, charger power, walking distance, fleet size. It holds — except with 60-kilowatt chargers, which we flag. One command rebuilds routes, timetable, charging and the constraint check for any list of stations. Thank you."

---

## 想定される質問と答え（英語、短く）

| 質問 | 答えの要点 |
|---|---|
| Why only 12.4% of the unserved? | 500 buses, a 20-minute floor on every route, and roads a 12 m bus fits. The ILP proves nothing better exists under these rules. 600 buses give only +5.2%; a 300 m walk standard would count 1.01 M. |
| Are the roads really wide enough? | Satellite check of 102 points; we tightened the rules where roads were narrow (no GPS evidence on residential streets, PWD minor roads only if ≥ 30 m right-of-way). Remaining risk: some narrow spots even on roads DTC buses use today. |
| 21,000 riders for 500 buses is low. | Feeders serve the edge of the network, by design. Most buses on quiet routes are the 20-minute minimum service; above the floor buses follow riders. The new-trip estimate has a range of 3,900–24,800. |
| Your waiting time weighted by population is longer. | Yes: 5.9 vs 5.0 min if weighted by population. We weight by riders because the square-root rule minimises riders' waiting; we report all three measures. |
| Why trust the induced-demand number? | Distance decay fitted on 182 Delhi stations (λ ≈ 700 m, bootstrap 431–1,238 m); weights from UK DfT TAG M3.2. We give low / central / high. Fares and ramp-up time are not modelled. |
| Don't you copy existing routes? | Max 69.8% with any one line, both directions. The stricter rule cost 4.2% coverage — we chose it. |
| Why 100 km / 120 kW / 400 m? | Mentors confirmed them as fair. Range 80–160 km all feasible (tightest 7.5 km left at 80 km); 60 kW chargers fail — flagged. |
| Chargers and depots? | Station end, at most 4 per station, 120 in total; nearest of 96 DTC depots for night charging. |
| Other stations? | Station list is an input; one command reruns everything. |

## 決勝までに用意するもの
- [ ] 9 枚のスライド（地図は docs/p4 のデモのスクリーンショット）
- [ ] 通しで 7 分を測る（2 回）
- [ ] 予備スライド
- [ ] デモ動画（提出用）
