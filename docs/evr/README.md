# 路線バス EV 置き換えシミュレータ（docs/evr）

いま走っている路線バスを国産の EV バス（いすゞ エルガEV ＝ 日野 ブルーリボン Z EV、トヨタ e-Palette、仮の中型車）に置き換えたらどうなるかを、自治体の担当者が地図の上で試すアプリです。最初の対象は横浜市営バスで、都市の設定ファイルと GTFS を差し替えれば他の都市でも動きます。

## 画面

| 画面 | 見られること |
| --- | --- |
| 全体 | 置き換えられる車の数と区分（A そのまま / B 昼に営業所で充電 / C 折り返し場で充電 / D 電池が足りない / R 通れない道）、条件（車両・季節・電池の状態・充電のしかた・台数）、充電口・受電のピーク・費用・CO2、系統ごとの見込み |
| 系統 | 道の条件（高さ制限・重さ制限・自動車専用道・狭い区間）、標高の断面、車ごとの電池残量、その系統だけ EV にしたときの数字 |
| 営業所と充電 | 夜の充電の負荷（着いた順 / 時間をずらす）、特別高圧（2,000 kW）の境、昼に空く充電口、折り返し場の充電器の候補 |
| 前提とデータ | 車両の公表の諸元と出どころ、書き換えられる前提、公表値との突き合わせ、出典 |

## ファイル

- `index.html`、`app.js`、`app.css`：画面。地図は [Leaflet 1.9](https://leafletjs.com/reference.html)（`vendor/leaflet`、BSD-2-Clause）で、線は canvas に描く。外のタイルは使わない。
- `sim.js`：計算の本体（ブラウザでも Node でも動く）。電池残量、営業所の充電、費用と CO2、折り返し場の候補。
- `charts.js`：グラフ（SVG を自前で描く）。
- `cities.js`：選べる都市の一覧。`data/<都市>.js` がない都市は飛ばす。
- `data/<都市>.js`：`PYTHONPATH=src python -m tsh.evr_build <都市> --fetch` が書くアプリ用データ（`window.EVR_DATA[都市]`）。`data/sample.js` は試験用の作りものの町。
- `basemap_yokohama.js`：横浜の下地（OpenStreetMap から作った線。ODbL）。

## データを作る

```sh
PYTHONPATH=src python -m tsh.evr_build yokohama --fetch   # 設定は src/tsh/evr_cities/yokohama.json
```

使うもの（生データはコミットしない）:

- 時刻表・経路：[GTFS](https://gtfs.org/documentation/schedule/reference/) / [GTFS-JP](https://www.mlit.go.jp/sogoseisaku/transport/sosei_transport_tk_000112.html)。横浜市営バスは [公共交通オープンデータセンター](https://www.odpt.org/) から（公共交通オープンデータ基本ライセンス）。
- 道路：[Overpass API](https://wiki.openstreetmap.org/wiki/Overpass_API) で OSM の [width](https://wiki.openstreetmap.org/wiki/Key:width)、`yh:WIDTH`（幅員の区分）、[lanes](https://wiki.openstreetmap.org/wiki/Key:lanes)、[maxheight](https://wiki.openstreetmap.org/wiki/Key:maxheight)、[maxweight](https://wiki.openstreetmap.org/wiki/Key:maxweight)、[oneway](https://wiki.openstreetmap.org/wiki/Key:oneway)、[motorroad](https://wiki.openstreetmap.org/wiki/Key:motorroad) を読む。
- 標高：[国土地理院 標高タイル](https://maps.gsi.go.jp/development/demtile.html)（DEM5A/5B/5C、DEM10B）。
- 線の圧縮：[Encoded Polyline Algorithm Format](https://developers.google.com/maps/documentation/utilities/polylinealgorithm)。

## 判定と計算の要点

- 道幅：[車両制限令](https://laws.e-gov.go.jp/law/336CO0000000265) 第 5 条（市街地）から、対面通行は 2 × 車幅 + 0.5 m、一方通行は 車幅 + 0.5 m の車道幅が要るとして印を付ける。エルガEV の幅（2.485 m）はディーゼルの大型車と同じなので、初期設定では「要確認」の印にとどめる。
- 通れない：高さ制限が車高（エルガEV 3.33 m）より低い、重さ制限が車両総重量より低い、制限速度 60 km/h 超の自動車専用道（メーカーの諸元表の注記）。
- 電力量：走行（重さに比例）+ 坂（上りで使い、下りで一部戻る）+ 空調と補機（時間に比例）。
- 車 1 台の 1 日（仕業）は公開されていないので、時刻表から便をつないで見積もる。
- 費用：車両の差額 − 補助（[商用車等の電動化促進事業](https://ataj.or.jp/subsidy/efv-f_taxibus_r7/)）+ 充電器。電気は [東京電力 EP 高圧](https://www.tepco.co.jp/ep/notice/pressrelease/2026/pdf/26x3202.pdf) の料金、CO2 は [環境省の排出係数](https://policies.env.go.jp/earth/ghg-santeikohyo/calc.html)。

## 試験

```sh
PYTHONPATH=src python3 -m pytest tests/test_evr.py tests/test_evr_sim.py tests/test_evr_ui.py -q
```

`test_evr_sim.py` は Node、`test_evr_ui.py` は Node と Playwright があるときだけ動く。
