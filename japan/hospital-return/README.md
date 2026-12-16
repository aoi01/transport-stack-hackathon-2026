# 通院の帰り便ナビ（三重県・POC）

病院の予約の時刻によって、診察のあと帰りのバスにすぐ乗れるか、1〜2時間待つかが変わります。このPOCは、オープンデータだけで「どの予約枠なら帰りの便に乗りやすいか」「診察が終わったらどの便で帰り、薬はどこで受け取るか」を出し、バス事業者向けには「昼の便が薄い病院」と「1便ずらしたときの効果」を出します。

- Web版（claude.ai のアーティファクト）：https://claude.ai/artifact/6sQLCUV7Ppdk8SQVDjmLfS
- MCP Apps 版：チャットの中に要点のカードを出し、全画面で同じ画面を開くMCPサーバー（[mcp-app/](mcp-app/)）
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
5. 「おすすめの予約」は、医療情報ネットに載っている外来の受付時間の中（受付開始以降。午後の受付がない病院では午前の受付終了まで）から、15分以内に乗れる見込みがいちばん高い枠を選びます。受付時間の外の枠は点線で示し、そちらのほうが見込みが高いときは一言添えます（予約制の診療科では午後に予約できる場合があるため）。以前は全16枠から選んでいたため、74病院のうち12病院で午後の受付がないのに午後の枠を、2病院で受付開始より前の枠をすすめていました（いちばん便の多い停留所、会計と薬30分の場合）。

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
web/                アーティファクトとして公開したページ（index.html）とデータ（web/data/*.json）。index.html は mcp-app/ でビルドして作る
mcp-app/            画面のソース（Web版とMCP Apps 版で共通）と、MCPサーバー
```

データを作り直すとき：`scripts/gtfs_extract_browser.js` を `https://api.gtfs-data.jp/v2/feeds` を開いたタブで実行して `window.__T` を `data/raw/transit_mie_raw.json` に保存し、`python3 scripts/build_data.py` を実行します。

## 画面のつくり

Web版とMCP Apps 版は、同じ画面のソースから作ります。`mcp-app/` で `npm run build` を実行すると、`dist/mcp-app.html`（MCP Apps 用。データを埋め込んだ1ファイル）と `web/index.html`（アーティファクト用。`web/data/*.json` を読み込む）の両方ができます。`web/index.html` は直接編集しません。

```
mcp-app/core.js        計算（予約枠ごとの見込み、診察後の帰り方、事業者向けの集計）
mcp-app/src/ui.js      画面（4つの画面と、チャットの中の小さいカード）
mcp-app/src/ui.css     見た目（色・文字の大きさ・角の丸みは変数にまとめてある）
mcp-app/src/web.js     Web版の入口（データの読み込み、選んだ内容の保存、#yoyaku などの切り替え）
mcp-app/src/view.js    MCP Apps 版の入口（ホストとのやりとり、テーマ、表示モード）
```

デザインの決めごと：

- 色は意味のあるところだけに使います。緑＝乗れる、黄色の斜線＝のりばで待つ、赤＝便がない・長く待つ。選んでいる項目と主なボタンは黒（ダークモードでは白）です。
- 病院と停留所はプルダウンではなく、その場で開く検索つきの一覧で選びます。予約枠はボタンを並べ、切り替えは2〜4択のボタンにしています。Claude の [MCP Apps デザインガイドライン](https://claude.com/docs/connectors/building/mcp-apps/design-guidelines)が、メニューやプルダウンはホストの枠で切れるので見えている操作部品を使うように求めているためです。
- MCP Apps 版では、色・文字の大きさ・角の丸み・フォントにホストのスタイル変数（`--color-background-primary` など）を使い、背景は透明にしています（[Blend your MCP App with Claude's theme](https://claude.com/docs/connectors/building/mcp-apps/transparent-theming)）。Web版では同じ変数名に自前の値を入れています。ライトとダークの両方に対応しています。
- 押せる部品は高さ44px以上、幅320pxから崩れないようにしています（同ガイドラインの Mobile guidelines）。
- 読み込み中は、できあがりと同じ形の骨組みを出します。

## MCP Apps 版

MCP Apps は、MCPサーバーのツールが `_meta.ui.resourceUri` で `ui://` の画面（HTML）を指し、ホスト（Claude など）がそれをチャットの中のサンドボックス化された iframe に表示する仕組みです（[公式ドキュメント](https://modelcontextprotocol.io/docs/extensions/apps)）。この版は公式の [quickstart](https://github.com/modelcontextprotocol/ext-apps/tree/main/examples/quickstart) と同じ構成です。

- ツール `kaeri_plan`：病院名・降りる停留所・予約の時刻・診察が終わった時刻・後払いの有無を受け取り、予約枠ごとの見込みをテキストで返し、画面 `ui://kaeri/mcp-app.html` を開きます。
- ツール `kaeri_list_hospitals`：選べる74病院の一覧。
- 画面は、まずチャットの中に小さいカード（inline）で出ます。おすすめの予約と数字を3つ、小さいグラフを1つ、ボタンを1つだけ載せています（ガイドラインの「データは4〜5点まで、操作は2つまで、カードの中でスクロールさせない」に合わせています）。病院や停留所を変えるのはチャットに任せます。
- 「くわしく見る」を押すと `requestDisplayMode` で全画面（fullscreen）に切り替わり、Web版と同じ4つの画面をタブで見られます。全画面に対応していないホストでは、その場で広がり、「小さく戻す」で戻ります。全画面では `hostContext.safeAreaInsets` を余白に使い、下に出るチャットの入力欄に重ならないようにしています。
- 利用者が画面で選び直すと、`updateModelContext` でモデルに今見ている内容を伝えます。
- 画面リソースには `_meta.ui.prefersBorder: false`（枠は自前で描く）と `_meta.ui.csp.resourceDomains: ["https://assets.claude.ai"]`（Claude のフォントを読み込めるようにする）を付けています。
- 画面のデータは gzip して HTML に埋め込んでいます（iframe は外部への通信が既定で禁止のため）。

```bash
cd mcp-app
npm install
npm run build      # web/data を src/data.b64 に詰めて dist/mcp-app.html を作り、../web/index.html も作り直す
npm test           # stdio でサーバーを立ち上げ、ツールと画面リソースを確かめる
npm run test:ui    # テスト用のホストで画面を開き、カード・全画面・ライト/ダーク・幅320pxまでを確かめる（Playwright と Chromium が必要）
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

ローカルでの画面の確認：`npm run test:ui` が `test/host.html`（[AppBridge](https://apps.extensions.modelcontextprotocol.io/api/modules/app-bridge.html) を使った最小のホスト）をビルドし、MCPサーバーと並べて立ち上げて、Playwright で開きます。このホストは Claude の代わりとして、ガイドラインの表にあるスタイル変数（`test/claude-tokens.js`）を渡し、カードの高さを画面からの通知に合わせ、全画面への切り替えに応じます。スクリーンショットは `test-shots/` に保存されます。公式の確認用ホストは [basic-host](https://github.com/modelcontextprotocol/ext-apps/tree/main/examples/basic-host) です。
