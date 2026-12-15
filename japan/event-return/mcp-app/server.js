// MCP server for 終演時刻アラート (MCP Apps). Same structure as the official ext-apps quickstart:
// https://github.com/modelcontextprotocol/ext-apps/tree/main/examples/quickstart
// The model (web/core.js) is shared with the web page, so the tool text and the screen give the same numbers.
import { registerAppResource, registerAppTool, RESOURCE_MIME_TYPE } from "@modelcontextprotocol/ext-apps/server";
import { McpServer } from "@modelcontextprotocol/server";
import fs from "node:fs";
import fsp from "node:fs/promises";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { z } from "zod";
import * as C from "../web/core.js";

const HERE = path.dirname(fileURLToPath(import.meta.url));
const DIST_DIR = path.join(HERE, "dist");
const DATA_DIR = path.join(HERE, "..", "web", "data");
const FILES = ["net", "mesh", "venues", "meta"];
const D = Object.fromEntries(FILES.map((f) => [f, JSON.parse(fs.readFileSync(path.join(DATA_DIR, f + ".json"), "utf-8"))]));
C.prep(D);
const resourceUri = "ui://shuen/mcp-app.html";
const DAY = { weekday: 1, saturday: 2, holiday: 4 };
// 熊本県とそのまわり（メッシュと時刻表のある範囲）
const BBOX = { la0: 32.0, la1: 33.25, lo0: 129.9, lo1: 131.35 };
const n10 = (x) => C.r10(x).toLocaleString("ja-JP");
const clamp = (x, a, b) => Math.min(b, Math.max(a, x));
const round5 = (x) => Math.round(x / 5) * 5;

function resolve(args) {
  const notes = [];
  let V = null;
  if (args.lat != null && args.lon != null) {
    const { lat, lon } = args;
    if (lat >= BBOX.la0 && lat <= BBOX.la1 && lon >= BBOX.lo0 && lon <= BBOX.lo1) {
      const id = `pt_${lat.toFixed(4)}_${lon.toFixed(4)}`;
      V = D.venues.find((v) => v.id === id);
      if (!V) {
        V = { id, name: args.venue || "指定した地点", area: `${lat.toFixed(4)}, ${lon.toFixed(4)}`, lat, lon, kind: "指定した地点", clear: 30 };
        D.venues.push(V);
      }
    } else notes.push(`緯度経度（${lat}, ${lon}）が熊本県の外なので、一覧の会場で計算しました。`);
  }
  if (!V) {
    V = C.findVenue(D, args.venue);
    if (!V) {
      if (args.venue) notes.push(`「${args.venue}」に合う会場が見つからないため、えがお健康スタジアムで計算しました（shuen_list_venues で一覧を確認できます。緯度経度を渡せば一覧にない場所でも計算できます）。`);
      V = D.venues.find((v) => v.id === "egao") || D.venues[0];
    }
  }
  const end = C.parseHM(args.end_time);
  if (args.end_time && end == null) notes.push(`終演時刻「${args.end_time}」が読めないため、21:00で計算しました。`);
  let share = args.transit_share ?? 0.3;
  if (share > 1) share = share / 100; // 30 と渡されたら30%
  return {
    venue: V.id,
    day: DAY[args.day] ?? 2,
    end: clamp(round5(end ?? 1260), 960, 1410),
    attendees: clamp(Math.round(args.attendees ?? 5000), 10, 100000),
    share: clamp(Math.round(share * 20) / 20, 0.05, 1),
    clear: args.clear_minutes != null ? clamp(round5(args.clear_minutes), 10, 90) : null,
    spread: args.spread === "near" ? "near" : "all",
    view: args.view ?? "kekka",
    notes,
  };
}

function summary(sel) {
  const R = C.evaluate(D, sel);
  const out = [...sel.notes];
  out.push(C.lead(R));
  out.push(`- 公共交通で帰る人：約${n10(R.transit)}人（来場${R.attendees.toLocaleString("ja-JP")}人×${C.pc(R.share)}）。退場は終演から${R.clear}分で均等。会場から2km以内に住む約${n10(R.walkers)}人は歩いて帰れるとした。`);
  out.push(`- 帰れない人：約${n10(R.ngPeople)}人（${C.pc(R.ng)}）。JRなどの鉄道なら帰れるかもしれない人：約${n10(R.railPeople)}人（${C.pc(R.rail)}、帰れないには入れていない）。`);
  out.push(`- 帰れない人を5%以下にできる終演：${R.safe5 != null ? C.hm(R.safe5) + "まで" : "なし"}（10%以下なら${R.safe10 != null ? C.hm(R.safe10) + "まで" : "なし"}）。会場の乗り場（${R.venueStops}か所）の最終便：${C.hm(R.lastDep)}。`);
  const pts = R.curve.filter(([e]) => e >= 1080 && e % 30 === 0).map(([e, ng]) => `${C.hm(e)} ${C.pc(ng)}`);
  out.push(`- 終演時刻ごとの帰れない割合：${pts.join("、")}`);
  if (R.dirs.length) {
    out.push(`- 会場の乗り場を出る便と乗りたい人（行き先ごと、多い順）：`);
    for (const d of R.dirs.slice(0, 6)) {
      out.push(`  - ${d.head}行き（${d.mode}）：${d.trips}便・${n10(d.seats)}人分に約${n10(d.people)}人${d.lack ? `、約${n10(d.lack)}人分足りない→臨時バス約${d.buses}台` : ""}（この行き先の最終 ${C.hm(d.last)}）`);
    }
  }
  if (R.munis.length) out.push(`- 帰れない人が多い市区町村：${R.munis.slice(0, 5).map((m) => `${m.name} 約${n10(m.people)}人`).join("、")}`);
  out.push(`データ：GTFSデータリポジトリの熊本県7フィード（${R.day.date}）、令和2年国勢調査 500mメッシュ人口、国土数値情報 鉄道（N02）。JR九州などの列車、主催者のシャトルバス、タクシー、迎えの車は含みません。客の住まいは人口からの推定です。`);
  return { text: out.join("\n"), R };
}

export function createServer() {
  const server = new McpServer({ name: "shuen-alert", version: "1.0.0" });

  server.registerTool(
    "shuen_list_venues",
    {
      title: "終演時刻アラート：会場の一覧",
      description: "終演時刻アラートで選べる熊本県の会場（スタジアム・ホール・アリーナ・野球場）と、それぞれの退場にかかる分の初期値を返す。一覧にない場所は shuen_check に緯度経度を渡せば計算できる。",
      inputSchema: z.object({}),
    },
    async () => {
      const list = D.venues.filter((v) => !v.id.startsWith("pt_")).map((v) => `${v.name}（${v.area}、${v.kind}、退場${v.clear}分）`);
      return { content: [{ type: "text", text: list.join("\n") + "\n曜日：weekday（2026年12月16日水曜のダイヤ）、saturday（12月19日）、holiday（12月20日日曜）" }] };
    },
  );

  registerAppTool(
    server,
    "shuen_check",
    {
      title: "終演時刻アラート",
      description:
        "熊本県のコンサート・試合・公演などで、終演時刻によって公共交通（バス・市電・熊本電鉄）で家の近くまで帰れなくなる客が何人いるかを出し、画面で見せる。終演時刻ごとの帰れない割合、帰れない人を5%以下にできる終演時刻、会場の乗り場を出る便と乗りたい人数（臨時バスの台数）、帰れない人が多い市区町村、地図（chizu）がある。会場名は一部でよい。",
      inputSchema: z.object({
        venue: z.string().optional().describe("会場名（一部でよい）。例：えがお健康スタジアム、熊本城ホール。lat/lon を渡すときはその場所の呼び名"),
        lat: z.number().optional().describe("一覧にない場所の緯度（熊本県内）"),
        lon: z.number().optional().describe("一覧にない場所の経度（熊本県内）"),
        day: z.enum(["weekday", "saturday", "holiday"]).optional().describe("曜日のダイヤ。初期値 saturday"),
        end_time: z.string().optional().describe("終演時刻（HH:MM、16:00〜23:30）。初期値 21:00"),
        attendees: z.number().int().min(10).max(100000).optional().describe("来場者数。初期値5000"),
        transit_share: z.number().min(0).max(100).optional().describe("公共交通で帰る人の割合（0〜1。30 のように%でもよい）。初期値0.3"),
        clear_minutes: z.number().int().min(10).max(90).optional().describe("終演から全員が会場を出るまでの分。初期値は会場ごと（20〜40分）"),
        spread: z.enum(["all", "near"]).optional().describe("客の住まい：all=県内に人口どおり、near=会場の近くほど多い"),
        view: z.enum(["kekka", "chizu", "about"]).optional().describe("最初に開く画面：kekka=終演時刻、chizu=帰れない地域の地図、about=データと計算"),
      }),
      _meta: { ui: { resourceUri } },
    },
    async (args) => {
      const sel = resolve(args || {});
      const { text, R } = summary(sel);
      const V = R.venue;
      const { notes, ...pick } = sel;
      return {
        content: [{ type: "text", text }],
        structuredContent: {
          ...pick,
          clear: R.clear,
          venue_name: V.name,
          custom_venue: V.id.startsWith("pt_") ? V : undefined,
          ng_share: Math.round(R.ng * 1000) / 1000,
          ng_people: Math.round(R.ngPeople),
          extra_buses: R.extra,
          safe5: R.safe5 != null ? C.hm(R.safe5) : null,
        },
      };
    },
  );

  registerAppResource(server, resourceUri, resourceUri, { mimeType: RESOURCE_MIME_TYPE }, async () => {
    const html = await fsp.readFile(path.join(DIST_DIR, "mcp-app.html"), "utf-8");
    return { contents: [{ uri: resourceUri, mimeType: RESOURCE_MIME_TYPE, text: html }] };
  });

  return server;
}
