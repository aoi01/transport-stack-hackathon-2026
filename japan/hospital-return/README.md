# 通院の帰り便ナビ（三重県・POC）

病院の予約の時刻によって、診察のあと帰りのバスにすぐ乗れるか、1〜2時間待つかが変わります。このPOCは、オープンデータだけで「どの予約枠なら帰りの便に乗りやすいか」「診察が終わったらどの便で帰り、薬はどこで受け取るか」を出し、バス事業者向けには「昼の便が薄い病院」と「1便ずらしたときの効果」を出します。

- Web版（claude.ai のアーティファクト）：https://claude.ai/artifact/6sQLCUV7Ppdk8SQVDjmLfS
- MCP Apps 版：チャットの中で同じ画面を開くMCPサーバー（[mcp-app/](mcp-app/)）
- 調査メモ（課題・データ・案）：https://claude.ai/artifact/BQHG4KRpfbbgKdTRN3Grth

## 画面

| 画面 | 誰が使う | 何が分かるか |
| --- | --- | --- |
| 予約の時間を選ぶ | 患者・家族 | 予約枠（8:30〜16:00、30分刻み）ごとに、15分以内に帰りの便に乗れる見込み、乗りそうな便、停留所での平均の待ち、8割の人が着く時刻 |
| 診察のあと | 患者・家族 | 会計と薬を病院で済ませた場合（初期値30分）と、後払いにして帰り道の薬局で受け取る場合（5分）の、乗る便と着く時刻。降りる停留所から600 m 以内の薬局が着く頃に開いているか |
| バス事業者向け | 事業者・自治体 | 病院を出る時刻が11〜14時（選べる）に均等に散らばるとき、いちばん便利な方面での平均の待ち。長い順のランキングと、1便だけ前後60分ずらしたときの効果 |

## 計算の方法

1. 予約の時刻に、診察までの待ち時間（令和5年受療行動調査の外来「診察等までの待ち時間」、病院の種類別）と診察時間（同調査）を足して、診察が終わる時刻の分布を作ります。2〜3時間と3時間以上の割合は総数の比（3.6:1.6）で分け、「不詳」は除いて割り直しています。病院の種類は病床数で決めます（500床以上＝大病院、100〜499＝中病院、20〜99＝小病院、三重大学病院＝特定機能病院）。
2. 会計と薬の時間、停留所まで歩く時間（建物を出るのに2分＋直線距離を毎分50 m）を足して、停留所に着く時刻の分布にします。
3. 病院から300 m 以内の停留所を出て、降りる停留所まで直通で行く平日の便（2026年12月16日 水曜のダイヤ）と突き合わせます。出発が遅くても先に着く便があれば、そちらを選びます。病院の近くで終点になる便（1〜2停留所先、病院から1 km 以内で終わる便）は除きます。
4. 事業者向けの「方面」は、病院の次に止まる停留所（同じ名前で400 m 以内は1つにまとめる）が同じ便のまとまりです。

## 入っていないもの

- 土曜・休日のダイヤ。近鉄とJRの列車（GTFSデータリポジトリにないため。伊勢鉄道は入っています）。
- 病院の送迎バス、予約制の乗合交通、乗り換えのある帰り方。
- 病院ごとの実際の待ち時間（全国の分布を使っています）。三重大学病院は300 m 以内の停留所が「大学病院」（みえブルーライン、平日13便）だけです。

## データと出典

- 医療情報ネット（ナビイ）オープンデータ、2026年6月1日時点（厚生労働省、[公共データ利用規約 第1.0版](https://www.digital.go.jp/resources/open_data/public_data_license_v1.0)）。病院の位置・病床数・外来受付時間、薬局の位置・営業時間を加工して使用。[配布ページ](https://www.mhlw.go.jp/stf/seisakunitsuite/bunya/kenkou_iryou/iryou/newpage_43373.html)
- 令和5年受療行動調査（厚生労働省）。[調査のページ](https://www.mhlw.go.jp/toukei/list/34-17.html)
- GTFS-JP：[GTFSデータリポジトリ](https://gtfs-data.jp/)経由、三重県の40フィード（各事業者・自治体、CC BY 4.0）。バスネット津、伊賀市、いなべ市、伊勢市、伊勢鉄道、亀山市、川越町、紀宝町、木曽岬町、菰野町、熊野市、桑名市、松阪市、三重交通（南紀・中勢・伊賀・志摩・松阪・四日市・桑名・伊勢営業所）、明和町、南伊勢町、名張市、大台町、尾鷲市、生活バス四日市、志摩市、鈴鹿市、多気町、鳥羽市、東員町、津エアポートライン、津市、度会町、四日市市。一覧は [web/data/feeds.json](web/data/feeds.json)。

## フォルダ

```
data/raw/           ブラウザで取り出した中間データ（病院・薬局、病院ごとの便）
scripts/            gtfs_extract_browser.js（GTFSの取り出し）、build_data.py（web/data を作る）
web/                アーティファクトとして公開したページ（index.html）とデータ（web/data/*.json）
mcp-app/            MCP Apps 版（サーバーと画面）
```

データを作り直すとき：`scripts/gtfs_extract_browser.js` を `https://api.gtfs-data.jp/v2/feeds` を開いたタブで実行して `window.__T` を `data/raw/transit_mie_raw.json` に保存し、`python3 scripts/build_data.py` を実行します。

## MCP Apps 版

MCP Apps は、MCPサーバーのツールが `_meta.ui.resourceUri` で `ui://` の画面（HTML）を指し、ホスト（Claude など）がそれをチャットの中のサンドボックス化された iframe に表示する仕組みです（[公式ドキュメント](https://modelcontextprotocol.io/docs/extensions/apps)）。この版は公式の [quickstart](https://github.com/modelcontextprotocol/ext-apps/tree/main/examples/quickstart) と同じ構成です。

- ツール `kaeri_plan`：病院名・降りる停留所・予約の時刻・診察が終わった時刻・後払いの有無を受け取り、予約枠ごとの見込みをテキストで返し、画面 `ui://kaeri/mcp-app.html` を開きます。画面は結果を受け取って該当の病院と停留所を表示し、利用者が画面で選び直すと `updateModelContext` でモデルに今見ている内容を伝えます。
- ツール `kaeri_list_hospitals`：選べる74病院の一覧。
- 画面のデータは gzip して HTML に埋め込んでいます（iframe は外部への通信が既定で禁止のため）。

```bash
cd mcp-app
npm install
npm run build      # web/data を src/data.b64 に詰めて dist/mcp-app.html を作る
npm test           # stdio でサーバーを立ち上げ、ツールと画面リソースを確かめる
```

Claude Desktop で使う（ローカルの stdio サーバー。設定ファイルは macOS では `~/Library/Application Support/Claude/claude_desktop_config.json`。[MCPの公式ドキュメント](https://modelcontextprotocol.io/docs/develop/connect-local-servers)）：

```json
{
  "mcpServers": {
    "kaeri-binavi": {
      "command": "node",
      "args": ["/絶対パス/transport-stack-hackathon-2026/japan/hospital-return/mcp-app/main.js", "--stdio"]
    }
  }
}
```

claude.ai（Web）で使う：`npm run serve` で `http://localhost:3001/mcp` に立て、`npx cloudflared tunnel --url http://localhost:3001` で公開URLを作り、設定の「コネクタ」→「カスタムコネクタを追加」に登録します（[公式の手順](https://modelcontextprotocol.io/extensions/apps/build.md)）。

ローカルでの画面の確認：`npx vite build -c vite.host.config.js` で `test/host.html`（AppBridge を使った最小のホスト）を作り、`npm run serve` と並べて `test-dist/` を配信し、`test/ui.cjs`（Playwright）で開きます。公式の確認用ホストは [basic-host](https://github.com/modelcontextprotocol/ext-apps/tree/main/examples/basic-host) です。
