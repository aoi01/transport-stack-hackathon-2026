# 問題4 決勝の発表（7 分 + 質疑 3 分）の骨組み

- 決勝: 12/11、上位 5 チームが 17:10 JST から発表（約 7 分 + 質疑 3 分）。審査員は Priyadarshi（BCG MD）、Sreenivas Bandari（ONDC）、Pravesh Biyani 教授（IIIT Delhi）。
- 要項の審査基準: **Coverage achieved while meeting every operating constraint**（すべての運行の条件を守ったうえで、どれだけカバーしたか）。
- 話の筋: **「条件を 1 つも破らずに、500 台でどこまでカバーできるか」に、証明された最大（106.5 万人）の 99.75% を保った解（106 万人）で答える。そのうえで、要項の「カバーと本数のバランス」に、両端の 2 つの計画（20 分間隔なら 79 万人・待ち半分）を数字で見せて答える。** 1 枚のスライドで大きく見せる数字は 1 つだけにする。
- 7 分は英語でおよそ 900 語（1 分 130 語）。
- 数字は 2026-12-08 夕方のカバー最大・一方通行 6 m の本番（183 駅、全路線・終日 30 分間隔以内、500 台すべてを最低限の運行に、1 駅あたりの路線の上限なし、一方通行の道は車道 6 m で可。106 駅・205 路線）。出典は `results/p4/feeder_summary.json`, `feeder_stations.csv`、前の版との比較は `docs/p4_maxcov_oneway.md`, `docs/p4_max_coverage.md`。比べた案の表（`compare.csv`）は一方通行 6 m を入れる前の実行。
- 感度・利用者の幅・重なり・衛星写真・電気バスの厳しい条件は、**前の本番（20 分間隔・89 路線）で調べた数字**。発表で使うときは「前の計画で確かめた方法」と言うか、今の本番で回し直してから使う。
- 仮定（航続距離・充電器・歩く距離など）について、発表では **"fair assumptions"** とだけ言う。一方通行の道は車道 6 m で可（12/8 にメンターに確認済み: "sure, if that's part of the feeder route"）。両方向の道は片側 6 m 以上（両方向で 12 m）。

---

## スライドごとの構成

| # | 時間 | タイトル | 画面に出すもの | 伝えること |
|---|---|---|---|---|
| 1 | 0:00–0:30 | One million people, every rule kept | 地図（205 路線を色分け）と、大きく **1,062,764 people** | 結論を先に |
| 2 | 0:30–1:10 | The gap: 5.86 M people, no bus stop within 400 m | 地下鉄の駅と、バス停の無い地域の濃淡 | 何が問題か |
| 3 | 1:10–2:10 | Constraints first, then coverage | 条件（道幅: 両方向 12 m・一方通行 6 m、一方通行の向き、7 km、渋滞、航続距離）と、使ってよい道 4,524 km の地図 | 条件を先に固めた |
| 4 | 2:10–3:10 | Proven optimal coverage | 整数計画の式（予算つき最大カバー）。候補 8,951 本・183 駅。「proven maximum 1,065,426; we keep 99.75% for more riders」。比較の棒（一方通行 6 m を入れる前の実行で、放射状 −38%、駅を先に 62 に決める −19%〜−29%、しかも電池が足りない） | 選び方が最適 |
| 5 | 3:10–4:00 | Reach against frequency | 2 つの計画の表: 20 分間隔 78.9 万人・待ち 5.7 分 / 30 分間隔 106.3 万人・待ち 11.9 分 | 要項の「バランス」に数字で答える。審査基準がカバーなので 30 分を選んだ |
| 6 | 4:00–4:45 | Every bus finishes the day | 1 台の 1 日の電池の残り。500 台すべて 100 km 以内、最も少ない残り 24.0 km。充電器 206 台、どの駅の端でも同時に充電するのは 4 台まで（路線が 8 本の駅でも順番に使う） | 電気バスとして動く |
| 7 | 4:45–5:35 | Not a copy of today's buses | 全 205 路線が、既存の 1 系統と 70% を超えて重ならない（上り・下り合わせて）。バス停 400 m 間隔で、今のバス停の隙間を埋めて駅につなぐ | 要項「既存路線をなぞらない」 |
| 8 | 5:35–6:20 | Who is still not covered, and why | 残りの人の半分以上は 12 m のバスが入れない細い道の地域（前の計画で調べた内訳）。台数を足しても届かない → ミニバス・e-rickshaw の出番 | 限界を正直に |
| 9 | 6:20–7:00 | Checked, and rerunnable | 制約チェック 10 項目すべて合格、時刻表の便の間を数え直し（最大 30 分）、コマンド 1 行、デモの URL / QR | 検証と再現性 |

予備スライド（質疑用）: 駅ごとの結果と路線の無い理由（`feeder_stations.csv`）/ 時間帯ごとの所要時間 / 充電の時刻表 / 待ち時間 3 通りの表 / 比べた案の表 / 衛星写真の道幅の表（前の計画）/ 前の計画の感度分析の表。

---

## 台本（英語）

### 1. One million people, every rule kept（30 秒）
"Delhi's metro is fast — once you reach it. We designed feeder routes for 500 electric buses that break none of the operating rules. With them, **1,062,764 people who today have no bus stop within 400 metres** get one, linked to a metro station — within a quarter of one percent of the proven maximum under the rules. Here is how, and what it costs."

### 2. The gap（40 秒）
"Inside Delhi, 5.86 million people live more than 400 metres from any bus stop. Many are near enough to a metro station to use it, but too far to walk. That is the first-and-last-mile gap. Our job: close as much of it as we can with 500 buses."

### 3. Constraints first（60 秒）
"We started from the rules, not from the map. A road counts only if a 12-metre bus really fits: more than 6 metres for each direction — so 12 metres on a two-way road, 6 on a one-way road. Measured road widths first, then PWD records, roads where buses already run, and OpenStreetMap. That leaves 4,524 km of road. On it, every route is at most 7 km each way, follows one-way streets legally, and runs at least every 30 minutes all day. Trip times come from bus GPS on the very roads each route uses, by hour and direction, with slack for a slow day — so a route is planned at its 6 pm time on a bad weekday, not its noon time."

### 4. Proven optimal coverage（60 秒）
"Which routes? Adding the best route one at a time wastes buses on overlap. We wrote it as an integer programme over 8,951 candidate routes around all 183 Delhi stations with metro demand, including detours through dense neighbourhoods: maximise the people covered, each person counted once, where each route costs the buses it needs to run every 30 minutes even in the slowest hour. The solver proves the maximum: 1,065,426 people. We keep 99.75% of it and, within that, pick the routes more people will ride: 1,062,764 people, 205 routes at 106 stations. Radial routes reach 38% fewer. Fixing a list of 62 busy stations in advance reaches 19 to 29% fewer — and then the buses crowd onto too few stations to charge."

### 5. Reach against frequency（50 秒）
"The brief asks us to balance reach against frequency, so we built both ends. With a 20-minute floor, the same 500 buses reach 789,000 people and riders wait under 6 minutes. With a 30-minute floor they reach 1,063,000 — 35% more people — and the wait doubles to about 12 minutes. The judging criterion is coverage, so we chose the second. It is one parameter: a city that prefers frequency sets it to 20 and reruns."

### 6. Every bus finishes the day（45 秒）
"These are electric buses, so we simulated every bus through the day: trips, 5-minute layovers on 120-kilowatt chargers at the station end, and depot runs. With a 100-kilometre range — the cautious end of our fair assumptions — all 500 buses finish the day, the tightest with 24 km left. At busy stations with up to eight routes, the routes take turns on at most four chargers, and we stagger their departures — we checked minute by minute that no station end ever charges more than four buses."

### 7. Not a copy of today's buses（50 秒）
"The brief says: don't copy existing services. No feeder shares more than 70% of its path with any existing bus line, counting both directions. Yes, we share roads with buses — those are the roads we know a bus fits. What we add are stops every 400 metres that fill the gaps, and a direct link to the metro."

### 8. Who is still not covered（45 秒）
"Who is left? We sorted every uncovered person by the reason. More than half live where the only roads are too narrow for a 12-metre bus; another fifth are near usable roads that do not connect to a station within 7 km. More buses cannot reach them. That is where minibuses or e-rickshaws come in — and where measuring road widths would pay off most."

### 9. Checked, and rerunnable（40 秒）
"Every route passes all ten constraint checks, and we read the departure gaps and charger use from the timetable itself, not from the plan. One command rebuilds routes, timetable, charging and the constraint check for any list of stations. Thank you."

---

## 想定される質問と答え（英語、短く）

| 質問 | 答えの要点 |
|---|---|
| Why only 18% of the unserved? | 500 buses and roads a 12 m bus fits. The ILP proves 1,065,426 is the most possible under these rules; we keep 99.75% of it for more riders. Of the rest, more than half have only narrow roads (measured on the previous plan) — no number of 12 m buses reaches them. |
| A 30-minute bus is not attractive. | True — riders wait about 12 min. The brief judges coverage, and every route still runs all day. With a 20-minute floor we reach 789,037 people at half the wait; it is one parameter. |
| 17,300 riders for 500 buses is low. | Feeders at the edge of the network, by design, and long headways bring fewer new trips. 140 routes carry < 50 riders a day. The 20-minute plan carries 27,600. |
| Are the roads really wide enough? | Satellite check of 102 points on earlier routes; we tightened the rules where roads were narrow. Remaining risk: some narrow spots even on roads DTC buses use today, and the check has to be redone on the final routes. |
| Is it really optimal? | Coverage: the maximum is proven (gap 0); we keep 99.75% of it. The second step that picks the most riders stopped at 900 s within 0.72% of its optimum. |
| Don't you copy existing routes? | No route shares more than 70% with any one line, both directions together. |
| Why 100 km / 120 kW / 400 m? | Fair assumptions; all are parameters. |
| Chargers and depots? | Station end, at most 4 per station end at any minute, 206 in total; nearest of 96 DTC depots for night charging. |
| Other stations? | Station list is an input; one command reruns everything. |

## 決勝までに用意するもの
- [ ] 9 枚のスライド（地図は docs/p4 のデモのスクリーンショット）
- [ ] 通しで 7 分を測る（2 回）
- [ ] 予備スライド
- [ ] デモ動画（提出用）
