# 決勝動画の台本と意図のやさしい解説

2026-12-10 作成、12月11日に Round 2 の動画の更新を追記。決勝（12月11日）で使う英語ナレーションつきの動画2本について、台本に何を入れたか、どういう意図で作ったか、何ができたかをまとめたものです。

## まず結論: 何を作って、何ができたか

英語の読み上げつきの決勝動画を2本、ElevenLabs の自然な声で作り直し、持ち時間ぎりぎりの長さにしました。

| | Round 1 用 | Round 2 用 |
|---|---|---|
| 長さ | 2分55秒（持ち時間3分） | 4分55秒（持ち時間5分） |
| 場面の数 | 16（前の版は12） | 21（前の版は15） |
| 読み上げる語数 | 421語 | 714語 |
| 今回足した内容 | 挨拶、主な数字、20分と30分のトレードオフ、締めのまとめ | 挨拶、データの使い方、比較のスライド、Rithala 駅への拡大、取り残された人の地図、締めのまとめ |
| 声つきの完成版（ElevenLabs のフロー「P4 finale narration (R1 + R2)」の中） | `finale_r1_en_elevenlabs_3min.mp4` | `finale_r2_en_elevenlabs_5min_v4.mp4`（12月11日の版。下の「12月11日の更新」） |

できたことは次の3つです。

- **声が自然になった。** ElevenLabs の声「Bella」（モデル Eleven v4）で、場面ごとに読み上げを作りました。
- **最初に名乗るようになった。** 2本とも「Team Promon、同志社大学、Problem 4」の挨拶で始まります。
- **持ち時間をほぼ使い切った。** 前の版は2分4秒と3分30秒でした。タイマーは時間ちょうどで止められるので、再生を始めるまでの数秒を見込んで5秒だけ短くしてあります。

提出の前に知っておいてほしいことも3つあります。くわしくは最後の節に書きました。

- 音は人の耳で通して聞いていません。提出の前に一度聞いてください。
- 挨拶にメンバーの名前と担当は入っていません。
- 声つきの完成版は ElevenLabs の中にあります。GitHub に入っているのは、台本、作るためのスクリプト、声なしの動画です。

## 12月11日の更新（Round 2 の動画）

Round 1 のあとに、Round 2 の動画を3回直しました。いま使う版は `finale_r2_en_elevenlabs_5min_v4.mp4`（4分55秒、21場面）です。

| 版 | 変えたこと |
|---|---|
| 第1版（`_v2`） | Round 1 で審査員に聞かれた2点（取り残された人に届くか、地下鉄の利用者に対して足りるか）に、答える口調ではなく軽く触れる2文を入れた。0:13 の文と 2:29 の文。画面は前のまま |
| 第2版（`_v3`） | スライドを作り直した（白地、左上の黒い帯と太い見出し、緑と注意のオレンジ、書体は1つ）。デモに「What this is」の説明、「Try it」の3つのボタン、地図の凡例を足した |
| 第3版（`_v4`） | デモの場面（2:09〜3:20）を、実際の地図（道路と地名）が見える公開デモの画面に差し替えた。路線の線も道なりに描き直した |

**地図の差し替えについて。** 動画を録る環境からは地図の画像のサーバー（tile.openstreetmap.org）に届かず、第2版までのデモの場面は、灰色の地図の上に路線と人の分布だけが映っていました。第3版では、公開デモ（GitHub Pages）を実際の地図つきで撮った静止画5枚を、録画のデモの区間に重ねています（`scripts/p4_video/swap_demo_stills.py`）。場面の時刻は変えていないので、声はそのまま合います。

**線を道なりにしたことについて。** 前のデモは、路線を「交差点と交差点を結ぶ直線」で描いていました。道が交差点の間で曲がっていると、線が建物を横切って見えます。`python -m tsh.p4_shape` で、その直線を実際の道の形に置き換えました。変わったのは地図に描く線の座標だけで、計画の数字（届く人数、路線の長さ、時刻表など）は変わりません。いまの線は、区間の92.5%が道の形に沿っています。残りの7.5%は、道の形が見つからなかった区間で、直線のままです。

**終点での折り返しについて。** 205路線のうち198路線は「駅を出て終点で折り返し、同じ駅に戻る」往復の路線です。中央分離帯のある道は片側ずつ一方通行なので、次の切れ目まで走ってから反対の車線で戻ります。これは描き方の問題ではなく、実際の走り方です。ただし、終点で12mのバスが転回できるかは確かめていません。聞かれたら「現地での確認が必要」と答えてください。

## なぜ作ったか

決勝の発表を、英語で、時間内に、数字をまちがえずに届けるための動画です。要項が求める「Wi-Fi が落ちたとき用の画面録画」として運営に出せて、本番で話すときの手本にもなります。

今回の作り直しのねらいは3つです。

1. **声を自然にする。** 最初の版は RHVoice という昔ながらの合成音声で、機械的に聞こえました。ElevenLabs の声に替えて、審査員が聞き取りやすくしました。Round 1 の「Clarity and timing」（20点）に関わります。
2. **持ち時間をいっぱいに使う。** 声を替えた直後の版は Round 1 が2分4秒、Round 2 が3分30秒で、時間が余っていました。余った時間を、点の大きい項目（Round 1 はデモ、Round 2 は方法と検証）の説明に回しました。
3. **最初に挨拶とチーム紹介を入れる。** 誰が、どの問題に取り組んだのかを、最初の10秒で伝えます。

審査の項目と、動画のどこで答えているかの対応は次のとおりです。

| ラウンド | 審査の項目 | 点 | 動画で答えている場面 |
|---|---|---|---|
| R1 | Problem and solution（問題と解決策） | 30 | 冒頭のスライド。バス停が遠い人の数と、500台でつなげる人数 |
| R1 | Working results（動く成果） | 30 | デモの画面。全体、主な数字、Rithala 駅の路線、電池のグラフ |
| R1 | Innovation（新しさ） | 20 | 比較のスライド。単純な方法より多くの人に届くこと |
| R1 | Clarity and timing（明快さと時間） | 20 | 自然な声、字幕、3分より少し短い長さ |
| R2 | Relevance and fit（要項への適合） | 20 | 冒頭と最後。制約を全部守ったこと、コマンド1行で作り直せること |
| R2 | Technical quality, data use and validation（技術・データ・検証） | 35 | 方法のスライドと検証のスライド。同点のときの決め手になる項目 |
| R2 | Innovation（新しさ） | 20 | 最適だという証明と、単純な方法との比較 |
| R2 | Presentation, demo and Q&A（発表・デモ・質疑） | 25 | デモの画面と「まだできないこと」のスライド |

## Round 1（3分）の台本

Round 1 用の動画は2分55秒、16場面です。要項は「スライドは3枚まで、または動く成果を直接見せる」としているので、スライドは2種類（タイトルと比較）だけにして、まん中の約1分半はデモの画面を映しています。

表の「ねらい」の【追加】は今回足した場面、【言い直し】は前の版の文を直して声を作り直した場面です。印の無い場面は、前の版の声をそのまま使っています。

| 開始・画面 | 英語（読み上げる文） | 日本語訳 | ねらい |
|---|---|---|---|
| 0:00 タイトルのスライド | Hello, we are Team Promon, from Doshisha University in Japan. We took on Problem 4: a feeder bus network for Delhi's metro stations, with 500 electric buses. | こんにちは。日本の同志社大学から来た、チーム Promon です。私たちは Problem 4 に取り組みました。デリーの地下鉄の駅につなぐ支線バスの路線網を、電気バス500台で作る課題です。 | 【追加】最初の10秒で「誰が、どの課題に取り組んだか」を伝える。審査員は何チームも続けて見るので、名乗りが要る。 |
| 0:12 同じ画面 | Delhi's metro is fast, once you reach it. Five point eight six million people in Delhi live more than four hundred metres from any bus stop. | デリーの地下鉄は、駅まで行ければ速い乗り物です。でもデリーでは586万人が、どのバス停からも400mより遠くに住んでいます。 | 問題を数字1つで示す（Problem and solution、30点の前半）。 |
| 0:22 同じ画面 | With five hundred electric buses, we connect one million, sixty-two thousand of them to a metro station. | 電気バス500台で、そのうち106万2千人を地下鉄の駅につなぎます。 | 解決策の結果を1文で言う。いちばん覚えてほしい数字を早く出す。 |
| 0:30 同じ画面 | And every route keeps every rule in the brief: seven kilometres, roads wide enough for a twelve-metre bus, real traffic, and batteries that last the day. That is within a quarter of one percent of the proven maximum. | しかも、どの路線も要項のルールを全部守っています。7km以内、12mのバスが通れる広さの道、実際の渋滞、1日もつ電池。この人数は、証明された最大との差が0.25%以内です。 | 人数が多いだけでなく「ルールを守ったうえで、ほぼ最大」だと先に言う。 |
| 0:44 デモ: 市全体の地図。合格の印を囲む | This runs on this laptop, offline. Two hundred and five routes at one hundred and six stations. Every route passes all ten constraint checks. The badge is computed from the plan, not typed. | これは、このノートパソコンの上でネットなしで動いています。106駅に205路線。どの路線も10項目の制約の点検に全部合格しています。この合格の印は手で書いたものではなく、計画から計算して出しています。 | ここからデモ。動く成果を直接見せる（Working results、30点）。オフラインで動かすのは要項の指示どおり。 |
| 0:58 デモ: 左の数字の枠を囲む | The key numbers are computed from the plan itself: an average wait under 12 minutes, and 206 chargers at the station ends, never more than 4 at one station. | 主な数字は、計画そのものから計算しています。平均の待ち時間は12分未満。充電器は駅側に206台で、1つの駅に4台より多く置くことはありません。 | 【追加】乗る人にとっての数字（待ち時間）と、運営する側の数字（充電器）を1つずつ見せる。 |
| 1:09 デモ: Rithala 駅に拡大 | Let us zoom into Rithala. Each route has a stop every four hundred metres, and a bus every twenty to thirty minutes, from six in the morning to ten at night. | Rithala（リタラ）駅を拡大します。どの路線も400mごとに停留所があり、朝6時から夜10時まで、20〜30分に1本バスが来ます。 | 市全体の地図から1つの駅に寄り、計画が細かいところまで決まっていることを見せる。 |
| 1:19 デモ: 路線を1本開く | Trip times come from real October twenty twenty-six bus GPS on these exact roads, by hour. So the evening peak is planned at evening speed. | 所要時間は、まさにこの道を走ったバスの2026年10月の実際のGPSから、時間帯ごとに出しています。だから夕方のラッシュは、夕方の速さで計画しています。 | 配られたデータを本当に使っていることを示す。 |
| 1:30 デモ: 電池のグラフを囲む | This chart is one bus's whole day: fifteen five-minute top-ups at the station end, never below sixty-five kilometres of its hundred. | このグラフはバス1台の1日です。駅側で5分の継ぎ足し充電を15回。走れる100kmのうち、残りが65kmを下回ることはありません。 | 電気バスでいちばん心配される「電池切れ」に、グラフで答える。 |
| 1:39 デモ: 狭い場所の注意書きを囲む | And here our own satellite check flags a narrow spot. We show it, because road width is our biggest uncertainty. | そしてここでは、私たち自身の衛星写真の点検が、道の狭い場所に印をつけています。道幅はいちばん不確かな点なので、隠さずに見せます。 | 弱点を自分から見せる。要項が「まだできないことを正直に」と求めているため。 |
| 1:47 デモ: 取り残された人の地図 | The map also shows who is still left out, and why. Grey is people whose only roads are too narrow for any 12-metre bus. | 地図は、まだ取り残されている人と、その理由も示します。灰色は、12mのバスが通れない細い道しか近くに無い人たちです。 | 【言い直し】届かなかった人を理由つきで見せる。前の版は「Last,（最後に）」で始まっていたが、後ろに場面を足したので言い方を変えた。 |
| 1:57 デモ: 20分と30分の比較の表を囲む | There is a trade-off. A 20-minute floor reaches 789,000 people; 30 minutes reaches over 1 million. Coverage is the judging criterion, so we chose 30. | ここにはトレードオフがあります。最低20分に1本にすると届くのは78万9千人、30分に1本なら100万人を超えます。審査の基準は届く人数なので、30分を選びました。 | 【追加】「なぜ30分に1本なのか」という、いちばん聞かれそうな質問に先に答える。 |
| 2:10 比較のスライド | How we choose: an integer programme over eight thousand nine hundred and fifty-one candidate routes, which proves the best coverage the rules allow. | 選び方はこうです。8,951本の候補の路線を整数計画法にかけます。これで、ルールの中で届けられる最大の人数が証明できます。 | 新しさ（Innovation、20点）。「なんとなく良い」ではなく「これより良い答えは無いと証明できる」ことが売り。 |
| 2:20 同じ画面 | With the same five hundred buses, radial routes reach forty-one percent fewer people. Picking busy stations first reaches up to twenty-eight percent fewer, and their buses run out of battery. | 同じ500台でも、駅から放射状にのばす路線では届く人が41%少なくなります。利用者の多い駅を先に選ぶ方法では最大28%少なく、しかもバスが電池切れになります。 | もっと単純なやり方と比べて、差を数字で示す。 |
| 2:32 同じ画面 | What it cannot do yet: nineteen routes pass a spot that looked narrow on satellite images, and need a site check. One command reruns everything for any list of stations. | まだできないこと。19路線は、衛星写真で狭く見えた場所を通っていて、現地での確認が必要です。一方で、駅のリストを替えれば、コマンド1つで全部を計算し直せます。 | 【言い直し】限界を数字で言い、すぐ後に「やり直しが簡単」という強みを続ける。前の版の最後にあった「Thank you」は、締めの場面に移した。 |
| 2:44 タイトルのスライド | 500 electric buses, over 1 million more people within reach of the metro, and every rule in the brief kept. Thank you. | 電気バス500台。新しく100万人以上が地下鉄に手が届くようになり、要項のルールは全部守りました。ありがとうございました。 | 【追加】覚えてほしい3点だけをもう一度言って終わる。画面は最初のタイトルに戻る。 |

時間の配分は、挨拶と問題・解決が約45秒、デモが約1分25秒、比較と「まだできないこと」が約35秒、締めが約10秒です。

## Round 2（5分）の台本

Round 2 用の動画は4分55秒、21場面です。下の表は12月11日の版（`_v4`）の時刻と画面です。配点がいちばん大きい「技術・データ・検証」（35点）に時間を多く使い、方法のスライドに約1分15秒、検証と「まだできないこと」のスライドに約1分10秒をあてています。デモのうち4場面は、Round 1 と同じ声を使っています。【差し替え】は、前の版の文を Round 1 の詳しい文に替えた場面です。

| 開始・画面 | 英語（読み上げる文） | 日本語訳 | ねらい |
|---|---|---|---|
| 0:00 タイトルのスライド（黒の表紙） | Hello, we are Team Promon, from Doshisha University in Japan. We took on Problem 4: a feeder bus network for Delhi's metro stations, with 500 electric buses. | こんにちは。日本の同志社大学から来た、チーム Promon です。私たちは Problem 4 に取り組みました。デリーの地下鉄の駅につなぐ支線バスの路線網を、電気バス500台で作る課題です。 | 【追加】最初の10秒で「誰が、どの課題に取り組んだか」を伝える。審査員は何チームも続けて見るので、名乗りが要る。 |
| 0:13 「目的: バスではなく人」のスライド | Our objective is people, not buses: with 500 electric buses, reach as many residents with no bus stop nearby as the operating rules allow. | 目的はバスではなく人です。電気バス500台で、近くにバス停が無い人に、運行ルールの範囲でできるだけ多く届くようにします。 | 【11日に差し替え】Round 1 の質問（取り残された人に届くか）に軽く触れる。答える口調にせず、目的として言う。 |
| 0:23 成果のスライド（1,062,764人） | They bring one million, sixty-two thousand people who today have no bus stop within four hundred metres to within four hundred metres of a feeder stop linked to a metro station: eighteen percent of everyone in Delhi without a bus stop nearby. | この路線で、いま400m以内にバス停が無い106万2千人が、地下鉄の駅につながる支線バスの停留所から400m以内に入ります。デリーで近くにバス停が無い人全体の18%です。 | 成果を「人数」と「割合」の両方で言う。 |
| 0:39 「使える道」のスライド。根拠の順の枠を囲む | We started from the rules. A road counts only if a twelve-metre bus fits: more than six metres for each direction. We use measured widths first, then roads where buses run today, the PWD register, and OpenStreetMap. That leaves four thousand five hundred and twenty-four kilometres. | 私たちはルールから始めました。12mのバスが通れる道だけを数えます。条件は、片方向につき6mより広いことです。まず実測の道幅を使い、次に、いまバスが走っている道、PWD（公共事業局）の道路台帳、OpenStreetMap の順に使います。残ったのは4,524kmです。 | 方法の出発点。どの道を「使える」としたかを、根拠の強い順に説明する（技術・データ・検証、35点）。 |
| 0:59 同じスライド。候補の数を囲む | Around all one hundred and eighty-three stations with metro demand we built eight thousand nine hundred and fifty-one candidate routes up to seven kilometres, legal on one-way streets, aimed at people with no bus stop. | 地下鉄の利用がある183駅すべての周りに、7km以内の候補の路線を8,951本作りました。一方通行を守り、バス停が無い人のいる方へ向かう路線です。 | 「候補をたくさん作ってから選ぶ」という2段階の考え方を伝える。 |
| 1:13 データのスライド（データと使い道の表） | On the data: metro entry and exit counts pick the candidate stations and drive the rider estimate. Bus GPS gives each road's speed by hour and direction. Roads without a bus today use the area average, and a buffer lets the timetable hold on 85% of weekdays. | データについて。地下鉄の入場と出場の人数で候補の駅を選び、利用者の見積もりにも使います。バスのGPSからは、道ごとの速さを時間帯別・方向別に出します。いまバスが走っていない道には周りの平均を使い、平日の85%で時刻表を守れるように余裕の時間を入れています。 | 【追加】どのデータを何に使ったかをまとめて言う。「data use」は35点の項目に入っている。 |
| 1:32 整数計画法のスライド。式の枠を囲む | Then one integer programme chooses across the whole city: the most people covered, each counted once, where each route costs the buses it needs to run every thirty minutes even in its slowest hour. | 次に、1つの整数計画法で市全体からまとめて選びます。届く人数を最大にし、同じ人は1回だけ数えます。各路線には、いちばん遅い時間帯でも30分に1本走らせるのに必要なバスの台数が、費用としてかかります。 | 選び方の中身。駅ごとに別々に決めず、市全体で一度に決めるのが工夫。 |
| 1:46 同じスライド。証明した最大の数を囲む | The solver proves the maximum, one million, sixty-five thousand. We keep ninety-nine point seven five percent of it and pick the routes more people will ride. | 計算ソフト（solver）が最大を証明します。106万5千人です。私たちはその99.75%を保ったうえで、より多くの人が乗る路線を選びます。 | 【言い直し】「最大は証明済み。そこから少しだけ譲って、乗る人を増やした」という2段階を言う。前の版にあった放射状の路線との比較は、次の比較のスライドに移した。 |
| 1:56 比較のスライド | With the same five hundred buses, radial routes reach forty-one percent fewer people. Picking busy stations first reaches up to twenty-eight percent fewer, and their buses run out of battery. | 同じ500台でも、駅から放射状にのばす路線では届く人が41%少なくなります。利用者の多い駅を先に選ぶ方法では最大28%少なく、しかもバスが電池切れになります。 | 【追加】比較のスライドを1場面入れた。前の版では、方法の説明の最後に一言あるだけだった。 |
| 2:09 デモ: 市全体の地図（実際の地図） | Here is the plan, running offline. Two hundred and five routes at one hundred and six stations, and every route passes all ten constraint checks. | これが計画です。ネットなしで動いています。106駅に205路線、どの路線も10項目の制約の点検に全部合格しています。 | ここからデモ（発表・デモ・質疑、25点）。オフラインで動く実物を見せる。 |
| 2:19 デモ: Rithala 駅に拡大 | Let us zoom into Rithala. Each route has a stop every four hundred metres, and a bus every twenty to thirty minutes, from six in the morning to ten at night. | Rithala（リタラ）駅を拡大します。どの路線も400mごとに停留所があり、朝6時から夜10時まで、20〜30分に1本バスが来ます。 | 【追加】Round 1 と同じ声。1つの駅に寄って、計画の細かさを見せる。 |
| 2:29 デモ: 路線を1本開く | We also checked capacity against metro ridership, hour by hour: at the busiest hour, the fullest bus is 81% full. | 地下鉄の利用者に対して足りるかも、時間帯ごとに確かめました。いちばん混む時間帯でも、いちばん混むバスは定員の81%です。 | 【11日に差し替え】Round 1 の質問（地下鉄の利用者に対して足りるか）に軽く触れる。前の GPS の文は、データのスライド（1:13）で言っている。 |
| 2:39 デモ: 同じ路線の電池のグラフ | This chart is one bus's whole day: fifteen five-minute top-ups at the station end, never below sixty-five kilometres of its hundred. | このグラフはバス1台の1日です。駅側で5分の継ぎ足し充電を15回。走れる100kmのうち、残りが65kmを下回ることはありません。 | 【差し替え】同じく詳しい文に替えた。充電の回数（15回）まで言う。 |
| 2:48 デモ: 取り残された人の地図 | The map also shows who is still left out, and why. Grey is people whose only roads are too narrow for any 12-metre bus. | 地図は、まだ取り残されている人と、その理由も示します。灰色は、12mのバスが通れない細い道しか近くに無い人たちです。 | 【追加】届かなかった人を理由つきで見せ、残りは手抜きではなく道幅の限界だと伝える。 |
| 2:57 デモ: 20分と30分の比較の表 | The brief asks us to balance reach against frequency. Same five hundred buses: a twenty-minute floor reaches seven hundred and eighty-nine thousand people with a six-minute wait. A thirty-minute floor reaches one million, sixty-three thousand, with twelve. The judging criterion is coverage, so we chose thirty. It is one parameter. | 要項は、届く範囲と本数のバランスを取るよう求めています。同じ500台で、最低20分に1本なら届くのは78万9千人、待ち時間は6分。最低30分に1本なら106万3千人で、12分です。審査の基準は届く人数なので、30分を選びました。これは設定の数字1つで切り替えられます。 | トレードオフを数字で見せ、選んだ理由を言う。「設定1つ」と言って、方針が変わっても対応できると伝える。 |
| 3:20 検証のスライド | How we checked it. Ten constraint checks on every route, all pass. We did not trust the plan: we counted gaps and chargers from the timetable itself. No gap over thirty minutes, and never more than four buses charging at a station end. | どう確かめたか。全路線に10項目の制約の点検をかけ、全部合格です。計画の言い分は信じず、間隔と充電器の数を時刻表そのものから数え直しました。30分を超える間隔は無く、駅側で同時に充電するバスは4台以下です。 | 検証。計画を作ったプログラムの言い分ではなく、出力を数え直して確かめたことが信頼につながる。 |
| 3:37 同じスライド。後半の数字を囲む | We simulated all five hundred buses through the day, depot runs included: the lowest any bus reaches is twenty-four kilometres of a hundred. Coverage is proven optimal. And on satellite images, thirty-eight judged points lie on our final routes, and eight look narrower than ten metres. | 500台すべてを、車庫との行き帰りも含めて1日分シミュレーションしました。いちばん減るバスでも、100kmのうち24kmが残ります。届く人数は最適だと証明済みです。衛星写真では、判定した地点のうち38地点が最終の路線の上にあり、8地点は10mより狭く見えました。 | 検証の続き。良い結果だけでなく、狭く見えた8地点も同じ場面で言う。 |
| 3:56 「まだできないこと」のスライド | What it cannot do yet. Road width is inferred, not measured: nineteen of our two hundred and five routes pass a spot that looked narrow. They carry fourteen percent of the people we reach, and need a site check before service. | まだできないこと。道幅は実測ではなく推定です。205路線のうち19路線が、狭く見えた場所を通ります。この19路線は届く人の14%を担っていて、運行の前に現地での確認が必要です。 | 要項の「できないことを正直に」に答える。影響の大きさ（14%）まで言う。 |
| 4:11 同じスライド。後半を囲む | A thirty-minute bus is not attractive: we estimate seventeen thousand three hundred riders a day, thirty-five per bus. Our sensitivity runs were made on the previous plan. Battery and charger figures are assumptions the mentors called fair. | 30分に1本のバスは魅力的ではありません。利用者は1日1万7,300人、バス1台あたり35人と見積もっています。感度分析は1つ前の計画で行ったものです。電池と充電器の数字は仮定で、メンターからは妥当だと言われています。 | 限界の続き。質問で突かれる前に、自分から言っておく。 |
| 4:27 「作り直しと次の一歩」のスライド | Station list in: routes, timetable, charging plan and constraint check out, with one command. Next: a fresh width sample on the final routes, and minibuses or e-rickshaws for the people who live on narrow lanes. | 駅のリストを入れると、路線、時刻表、充電の計画、制約の点検が、コマンド1つで出てきます。次にやることは、最終の路線で道幅をもう一度サンプル調査すること。そして、細い路地に住む人たちのためのミニバスや電動リキシャです。 | 【言い直し】使い回せること（実装のしやすさ）と、次の一歩を言う。最後の「Thank you」は、まとめの場面に移した。 |
| 4:43 まとめのスライド（QRコードつき） | To sum up: over 1 million more people connected to the metro, every operating rule kept, and one command to rerun it. Thank you. We look forward to your questions. | まとめます。新しく100万人以上が地下鉄につながり、運行ルールは全部守り、コマンド1つで計算し直せます。ありがとうございました。ご質問をお待ちしています。 | 【追加】3点にまとめて終わり、そのまま5分の質疑に入れるようにする。 |

時間の配分は、挨拶と概要が約35秒、方法が約1分15秒、比較が約15秒、デモが約1分15秒、検証が約35秒、「まだできないこと」が約30秒、次の一歩とまとめが約30秒です。

## 用語と数字

台本に出てくる言葉は、次の11個が分かれば追えます。

| 言葉 | やさしい意味 |
|---|---|
| フィーダーバス（feeder、支線バス） | 家の近くと地下鉄の駅を結ぶ、短い路線のバス |
| カバー（coverage） | 停留所から400m以内に住む人の数。この動画では「いまバス停が遠い人のうち、新しく400m以内に入る人」を数える |
| 制約（constraint） | 要項が決めたルール。路線は7km以内、片側6mより広い道だけ、など。全路線を10項目で点検している |
| 整数計画法（integer programme） | 「この路線を選ぶ・選ばない」を1か0で表し、ルールを守りながら届く人数が最大になる組み合わせを探す計算 |
| 最適だという証明（gap 0） | これより良い答えは無い、と計算ソフト（solver）が示した状態 |
| 運行間隔と floor | バスが来る間隔。「30-minute floor」は、どの路線も最低30分に1本は走らせるという下限 |
| トレードオフ（trade-off） | 片方を良くすると、もう片方が悪くなる関係。ここでは「本数を増やす」と「届く人を増やす」 |
| GPS | バスの位置の記録。2026年10月の記録から、道ごと・時間帯ごとの速さを出した |
| 継ぎ足し充電（top-up） | 終点での短い充電。この計画では1回5分 |
| 感度分析（sensitivity） | 仮定の数字（電池で走れる距離など）を変えて、結果がどれだけ変わるかを見る確認 |
| 音声合成（TTS） | 文章を読み上げる声を作る技術。ElevenLabs はそのサービス |

台本の数字は、すべてリポジトリの中の結果から取っています。

| 数字 | 意味 | 出どころ |
|---|---|---|
| 586万人（5,864,686） | デリーで、どのバス停からも400m以上離れて住む人 | `docs/p4/data.json` の summary |
| 1,062,764人（18.1%） | 新しく支線バスの停留所から400m以内に入る人 | 同上 |
| 205路線・106駅 | 選ばれた路線と、路線がつく駅（候補は183駅） | 同上 |
| 8,951本 | 候補として作った路線の数 | `README.md` |
| 1,065,426人、99.75% | 証明された最大のカバーと、そのうち保った割合 | `README.md`、`docs/p4_optimality.md` |
| −41%、−18%、−28% | 放射状の路線、利用者の多い駅を先に選ぶ方法（2通り）との差 | `data.json` の compare |
| 789,037人と待ち5.7分 | 最低20分に1本にした計画 | `data.json` の plans |
| 待ち12分未満、充電器206台、1駅4台まで | 平均の待ち時間（11.8分）と充電器の数 | `data.json` の summary |
| 残り24km | 電池がいちばん減るバスの、いちばん少ない残り（100kmのうち） | 同上 |
| 38地点、8地点、19路線、14% | 衛星写真での道幅の点検の結果 | `data.json` の width_check |
| 17,292人、1台35人 | 1日の利用者の見積もり | `data.json` の summary |
| 85% | 時刻表どおりに走れる平日の割合（余裕の時間の決め方） | `README.md`、`docs/p4_technical_note.md` |

## どうやって作ったか

動画は「声を先に作り、その長さに合わせて画面を録り、最後に重ねる」順番で作りました。台本を1文だけ直すときは、その場面の声だけを作り直せます。

1. **台本を場面に分ける。** `scripts/p4_video/build.py` に、場面ごとの「画面の動き・読み上げる文・字幕」が書いてあります。Round 1 は16場面、Round 2 は21場面です。
2. **ElevenLabs で声を作る。** 場面ごとに1本ずつ、声「Bella」、モデル Eleven v4 で作りました。Eleven v4 には話す速さの設定がありません（[Eleven v4 の公式ページ](https://elevenlabs.io/docs/overview/capabilities/text-to-speech/eleven-v4)）。そのため動画の長さは、話す内容と、場面の間の「間」で調整しました。
3. **声の長さを測る。** 前後の無音を切り、秒数を `durations_elevenlabs.json` に記録します。
4. **画面を録る。** ブラウザを自動で動かす道具 Playwright で、スライドとデモを操作しながら録画します（[Playwright の録画の説明](https://playwright.dev/docs/videos)）。各場面は「声の長さ + 間」だけ映します。外への通信は全部止めて録るので、デモがオフラインで動く証拠にもなります（[通信を止める page.route と route.abort](https://playwright.dev/docs/network)）。
5. **字幕を焼き込む。** ffmpeg の [subtitles フィルター](https://ffmpeg.org/ffmpeg-filters.html#subtitles-1)で、字幕を映像の絵として書き込みます。どの再生ソフトでも必ず表示されます。ここまでで「声なしの動画」ができます。
6. **声を重ねる。** ffmpeg の [adelay](https://ffmpeg.org/ffmpeg-filters.html#adelay) で各場面の声を始まりの時刻までずらし、[amix](https://ffmpeg.org/ffmpeg-filters.html#amix) で1本に混ぜ、[loudnorm](https://ffmpeg.org/ffmpeg-filters.html#loudnorm) で音量をそろえます。映像は作り直さず、音だけを足します。

手順の3と6は ElevenLabs の中（Flows のサンドボックス）で行いました。作業に使ったクラウド環境からは、ElevenLabs の音声ファイルを取りに行けないためです。声なしの動画を GitHub 経由で ElevenLabs に渡し、そこで声を重ねています。

| ファイル | 役割 |
|---|---|
| `scripts/p4_video/build.py` | 台本（Round 1・Round 2 の場面の一覧）と、字幕の作り方 |
| `scripts/p4_video/slides.html` | 動画用のスライド |
| `scripts/p4_video/record.mjs` | Playwright で画面を操作して録画する |
| `scripts/p4_video/durations_elevenlabs.json` | 場面ごとの声の長さ、ElevenLabs の生成ID、読み上げた文 |
| `scripts/p4_video/build_silent.py` | 声の長さに合わせて「声なしの動画」を作る |
| `scripts/p4_video/mux_elevenlabs.py` | 声を重ねる（ElevenLabs のサンドボックスで実行する） |
| `docs/video/silent/` | 声なしの動画と、各場面の開始時刻 |
| `scripts/p4_video/swap_demo_stills.py` | デモの場面を、公開デモの静止画（実際の地図つき）に差し替える（12月11日） |
| `src/tsh/p4_shape.py` | デモの路線の線を道の形に沿わせる（描き方だけ。道路のデータ `data/` が要る） |

## 作り直し方と、まだできていないこと

### 台本を1文だけ直すとき

1. `scripts/p4_video/build.py` の `R1` か `R2` で、その場面の「読み上げる文」と「字幕」を直します。
2. ElevenLabs で、その1文だけ声を作り直します（声 Bella、モデル Eleven v4）。前後の無音を切って長さを測り、`scripts/p4_video/durations_elevenlabs.json` のその場面の `dur`、`generation_id`、`text` を書き換えます。
3. リポジトリの一番上のフォルダで次を実行して、声なしの動画を録り直します。

```bash
python -m http.server 8790 &
python scripts/p4_video/build_silent.py r1 r2
```

4. できた `docs/video/silent/` の動画と開始時刻（offsets）を ElevenLabs に渡し、`scripts/p4_video/mux_elevenlabs.py` で声を重ねます。

`python -m http.server` は Python に付いている簡易サーバーで、今いるフォルダの中身をブラウザから開けるようにします（[http.server の公式ドキュメント](https://docs.python.org/3/library/http.server.html)）。録画するブラウザは、このサーバー経由でスライドとデモを開きます。

長さを変えたいときは、`durations_elevenlabs.json` の `target_s`（いまは Round 1 が175秒、Round 2 が295秒）を変えます。場面と場面の間の「間」は、目標の長さから自動で計算されます（いまは Round 1 が0.75秒、Round 2 が0.83秒）。

### 確かめたこと

- 長さは175.1秒と295.2秒です。最後の声は、それぞれ174.0秒と294.0秒で終わります。
- 全37場面について、画面と字幕を1枚ずつ切り出して目で確かめました。
- どの場面にも声が入っていて、場面の間は無音になっていることを、音の波形で確かめました。
- 今回新しく作った10個の声を文字起こしにかけ、台本どおりに読まれていることを確かめました。

12月11日の第3版（`_v4`）では、次を確かめました。

- 長さは295.2秒で、前の版と同じです。場面の時刻も同じです。
- デモの区間（2:05〜3:25）を8枚の絵に切り出し、実際の地図と字幕が出ていることを目で確かめました。
- 声の大きさは、0:13 の文、2:29 の文、最後の場面で前の版とほぼ同じでした（平均 −19〜−21 dB）。

### まだできていないこと

- **2:09 の声は今も「running offline」と言っています。** 第3版の画面はオンラインの地図なので、気になる場合はこの1文だけ声を作り直します。
- **デモの場面は静止画です。** 地図が動く様子は映っていません。
- **線の7.5%は直線のままです。** 計画で使った道の表（`data/processed_v2/p4_final_oneway/roads.parquet`）があれば、もう一度 `python -m tsh.p4_shape` を流すと、残りも道なりになる見込みです。

- **人の耳では聞いていません。** 作業した AI は音を聞けません。発音の自然さや、固有名詞（Promon、Doshisha、Rithala）の読み方は、提出の前に一度通して聞いて確かめてください。
- **メンバーの名前と担当は入っていません。** 挨拶はチーム名、大学、課題までです。名前と担当が分かれば、挨拶の1場面だけ作り直せます。
- **声つきの完成版は ElevenLabs の中にあります。** 作業に使ったクラウド環境からは ElevenLabs のファイルを取りに行けないため、GitHub に入っているのは台本、スクリプト、声なしの動画です。完成版を GitHub にも置くには、ElevenLabs からダウンロードしたファイルを渡してもらう必要があります。
- **自分の声で話すなら、この台本は速めです。** 1分あたり約155語で読んでいます。英語が母語でない人が同じ時間で話すなら、【追加】の場面をいくつか減らすのが安全です。
- **以前からの課題はそのままです。** 道幅の現地での確認と、最終の計画での感度分析のやり直しは、動画の中でも「まだできないこと」として話しています。
