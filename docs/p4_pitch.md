# 問題4 決勝の発表: Round 1（3 分）と Round 2（5 分 + 質疑 5 分）

- 決勝: 2026-12-11、IIIT Delhi R&D Block。**Round 1**: 全 10 チーム、12:00–13:00 IST、**3 分（時間で打ち切り）+ 質問 1 分、スライドは 3 枚まで、または動くものを直接見せる**。**Round 2**: 上位 5 チーム、13:40–14:30 IST、**5 分 + 質疑 5 分**。表彰 14:40。
- スライドの PDF は **12/10 18:00（IST）** までに運営へ。デモはオフラインかローカルサーバーで動かし、Wi-Fi が落ちたとき用の短い録画を持っていく。HDMI の出るノートPCと充電器。
- 審査の点（要項の原文は `cmsg_01Pi3KDjjwPGV8hJCqnaFCBV1WhhfeyS8XkmP4WtAe1YMQ`）:
  - R1: Problem and solution 30 / **Working results 30（ライブデモ）** / Innovation 20 / Clarity and timing 20
  - R2: Relevance and fit 20 / **Technical quality, data use and validation 35（同点のときの決め手）** / Innovation 20 / Presentation, demo and Q&A 25（チーム全員が答える）
  - R2 の要項: 「動くデモを見せ、方法と、結果をどう確かめたかを説明し、**まだできないことを正直に言う**」
- 問題4 の要項の審査軸: **Coverage achieved while meeting every operating constraint**
- 数字は 2026-12-08 夕方の本番（183 駅、全路線・終日 30 分以内、500 台、一方通行の道は車道 6 m）。出典は `results/p4/feeder_summary.json`、道幅は `results/p4/width_check/production_summary.json`。数字の書き方は 1,062,764（デモの画面も同じ）
- 感度分析・利用者の幅・トレードオフ・電気バスの厳しい条件は、**前の計画（20 分・89 路線）で調べた数字**。使うときは「前の計画で確かめた方法」と言う
- 仮定（航続距離・充電器・歩く距離）は **"fair assumptions"**（12/5 にメンター確認）。一方通行の道は車道 6 m で可（12/8 にメンター確認）

---

## Round 1（3 分）: スライド 1 枚 → ライブデモ → スライド 1 枚

英語で 1 分 130 語として約 360 語。**2 分 45 秒で終わる**ように練習する（打ち切りに備えて、最後の 15 秒は削れる内容にする）。

| 時間 | 画面 | 審査の点 |
|---|---|---|
| 0:00–0:30 | スライド 1: 問題と答え。地図（205 路線）と大きく **1,062,764** | Problem and solution |
| 0:30–2:00 | ライブデモ（`http://localhost:8765/p4/`）: 全体 → Rithala を拡大 → 路線を 1 本クリック（間隔の表、電池のグラフ、道幅の警告）→ 「Why they are (not) covered」のヒートマップ | Working results |
| 2:00–2:45 | スライド 2: 比較の棒（放射状 −41%、駅を先に 62 に決めると −18〜−28% で電池が足りない）と、限界 1 行 | Innovation, results |

### 台本（英語）

**Slide 1 (30 s)** — "Delhi's metro is fast once you reach it. 5.86 million people in Delhi live more than 400 metres from any bus stop. With 500 electric buses, we connect **1,062,764** of them to a metro station — and every route keeps every rule in the brief: 7 km, roads wide enough for a 12-metre bus, real traffic, and batteries that last the day. That is within a quarter of one percent of the proven maximum."

**Demo (90 s)** — "This runs on this laptop, offline. 205 routes at 106 stations. Every route meets all ten constraint checks — the badge is computed from the plan, not typed. Let me zoom into Rithala. Each route has its stops every 400 metres, buses by time of day, and a bus every 20 to 30 minutes from 6 am to 10 pm. Trip times come from real October 2026 bus GPS on these exact roads, by hour — so the evening peak is planned at evening speed. This chart is one bus's whole day: 15 five-minute top-ups at the station end, never below 65 km of its 100. And here our own satellite check flags a narrow spot — we show that, because road width is our biggest uncertainty. Last, who is still left out, and why: grey is people whose only roads are too narrow for any 12-metre bus."

**Slide 2 (45 s)** — "How we choose: an integer programme over 8,951 candidate routes, which proves the best coverage the rules allow. Simpler methods with the same 500 buses: radial routes reach 41% fewer people; picking busy stations first reaches up to 28% fewer, and their buses run out of battery. What it cannot do yet: 19 routes pass a spot that looked narrow on satellite images and need a site check. One command reruns everything for any list of stations. Thank you."

---

## Round 2（5 分）: 5 枚 + デモ

約 650 語。**検証とできないことに 1 枚ずつ**使う（技術点 35 点と、要項の「正直に」）。

| # | 時間 | タイトル | 画面 | 審査の点 |
|---|---|---|---|---|
| 1 | 0:00–0:30 | One million people, every rule kept | 地図と 1,062,764、18.1% of 5.86 M | Fit |
| 2 | 0:30–1:30 | Constraints first, then proven coverage | 道の根拠の順（Papli 実測 → GTFS/GPS → PWD → OSM）、使ってよい道 4,524 km、整数計画の式、C* = 1,065,426（gap 0）、比較の棒 | Technical, Innovation |
| 3 | 1:30–2:45 | Live demo | 上の R1 と同じ流れを短く + 「Same 500 buses, two service floors」の表 | Demo |
| 4 | 2:45–3:45 | How we checked it | 10 項目の制約チェック、時刻表から便の間（最大 30 分）と同時充電（4 台以下）を数え直し、全 500 台が電池内（最小 24.0 km）、最適性の証明、道幅の衛星点検を本番の路線に当てた結果 | Validation |
| 5 | 3:45–4:30 | What it cannot do yet | 道幅は推定（19 路線・151,864 人が要現地確認）、30 分間隔で利用者は 1 日 17,292 人、感度分析は前の計画、電気バスの数値は仮定 | Validation（正直さ） |
| 6 | 4:30–5:00 | Rerunnable, and what is next | コマンド 1 行、対象駅は入力。次: 本番の路線で道幅の新しい標本、ミニバス・e-rickshaw で細い道の人へ | Fit |

### 台本（英語）

**1 (30 s)** — "We designed feeder routes for 500 electric buses that break none of the operating rules in the brief. They bring **1,062,764 people** who today have no bus stop within 400 metres to within 400 metres of a feeder stop linked to a metro station — 18% of everyone in Delhi without a bus stop nearby."

**2 (60 s)** — "We started from the rules. A road counts only if a 12-metre bus fits — more than 6 metres for each direction — using measured widths first, then roads where buses run today, the PWD register, and OpenStreetMap. That leaves 4,524 km. Around all 183 stations with metro demand we built 8,951 candidate routes up to 7 km, legal on one-way streets, aimed at people with no bus stop. Then one integer programme chooses across the whole city: the most people covered, each counted once, where each route costs the buses it needs to run every 30 minutes even in its slowest hour. The solver proves the maximum, 1,065,426; we keep 99.75% of it and pick the routes more people will ride. Radial routes reach 41% fewer."

**3 (75 s)** — デモ（R1 の台本の中ほどを短く）。最後に: "The brief asks us to balance reach against frequency. Same 500 buses: a 20-minute floor reaches 789,000 people with a 6-minute wait; a 30-minute floor reaches 1,063,000 with 12. The judging criterion is coverage, so we chose 30. It is one parameter."

**4 (60 s)** — "How we checked it. Ten constraint checks on every route, all pass. We did not trust the plan: we counted gaps and chargers from the timetable itself — no gap over 30 minutes, never more than four buses charging at a station end — and simulated all 500 buses through the day, depot runs included: the lowest any bus reaches is 24 km of 100. Coverage is proven optimal. And we checked road width on satellite images: 38 judged points lie on our final routes, and 8 look narrower than 10 metres."

**5 (45 s)** — "What it cannot do yet. Road width is inferred, not measured: 19 of our 205 routes pass a spot that looked narrow; they carry 14% of the people we reach, and need a site check before service. A 30-minute bus is not attractive: we estimate 17,300 riders a day, 35 per bus. Our sensitivity runs were made on the previous plan. Battery and charger figures are assumptions the mentors called fair."

**6 (30 s)** — "Station list in, routes, timetable, charging plan and constraint check out — one command. Next: a fresh width sample on the final routes, and minibuses or e-rickshaws for the half of the uncovered who live on narrow lanes. Thank you."

---

## 想定される質問と答え（英語、短く）

| 質問 | 答えの要点 |
|---|---|
| Why only 18% of the unserved? | 500 buses and roads a 12 m bus fits. The ILP proves 1,065,426 is the most possible under these rules. Of 5.86 M, at most 21.9% can be reached by 12 m buses within 7 km of a metro whatever the fleet; 54% have only narrow roads. |
| 17,300 riders for 500 buses (35 per bus) is low. Would an operator run this? | The brief judges coverage; these are edge-of-network feeders with 30-min headways. The 20-minute plan carries 27,600 with a 6-minute wait — one parameter. |
| Why is the evening peak headway the longest (25 min)? | Same buses all day; evening traffic makes each round trip longer. Moving buses between periods is next work. |
| Are the roads really wide enough? | Inferred from measured widths, bus routes, PWD and OSM. Our satellite check: 8 of 38 judged points on the final routes look < 10 m; 19 routes (14% of people) flagged for site check. If they are dropped without re-planning, ~910,900 people remain. |
| How did you use the metro entry/exit data? | Station demand decides which stations are candidates and drives the rider estimate that picks among equally good coverage plans and shares buses. Coverage itself is people (WorldPop), as the brief's coverage metric suggests. |
| Is it really optimal? | Coverage: proven (gap 0). The rider stage stopped at 900 s within 0.72% of its optimum. |
| Where are chargers? Power? Night charging? | At the station end, at most 4 per end, 206 in total; nights at the nearest of 96 DTC depots. Grid connection and land are not checked. |
| Don't you copy existing routes? | No route shares more than 70% with any one bus line, both directions together. We share roads where we know a bus fits, and add stops every 400 m. |
| What did you carry over from Phase 1? | The bus GPS processing: link speeds by hour and direction, used for every route's trip time. |
| Other stations? | The station list is an input; one command reruns everything. |

## 決勝までに用意するもの

- [ ] R1 のスライド 2 枚 + R2 のスライド 5 枚（地図はデモの画面）→ PDF にして 12/10 18:00 IST までに送る
- [ ] Wi-Fi を切ったノートPCで、R1 を 2 分 45 秒以内で 2 回、R2 を 5 分以内で 2 回通す
- [x] 台本どおりの動画（12/8、声は RHVoice の合成音声）: `docs/video/finale_r1_en.mp4`（2 分 25 秒）、`finale_r2_en.mp4`（4 分 8 秒）。12/8 時点の台本から `python scripts/p4_video/build.py r1 r2` で作ったもの
- [x] ElevenLabs の自然な声で作り直した動画（12/10）: Round 1 用 2 分 55 秒、Round 2 用 4 分 55 秒。冒頭にチームの挨拶を入れ、場面を足して持ち時間の 5 秒手前まで使った。`scripts/p4_video/build.py` の台本はこの版のもの。台本の全文・日本語訳・ねらいは [`p4_video_guide_ja.md`](p4_video_guide_ja.md)。声つきの完成版は ElevenLabs にあり、リポジトリには声なしの動画（`docs/video/silent/`）と作るためのスクリプトがある
- [ ] 質問の担当を決める（方法 / 検証・道幅 / 運行・電気バス / デモ）
- [ ] 予備スライド: 駅ごとの結果、充電の時刻表、比較の全行、前の計画の感度分析、道幅の点検の表
