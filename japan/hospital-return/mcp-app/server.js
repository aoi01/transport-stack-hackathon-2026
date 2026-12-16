// MCP server for 通院の帰り便ナビ (MCP Apps). Follows the official ext-apps quickstart:
// https://github.com/modelcontextprotocol/ext-apps/tree/main/examples/quickstart
// The UI resource asks the host for no border and for Claude's font origin, as described in
// https://claude.com/docs/connectors/building/mcp-apps/transparent-theming
import { registerAppResource, registerAppTool, RESOURCE_MIME_TYPE } from "@modelcontextprotocol/ext-apps/server";
import { McpServer } from "@modelcontextprotocol/server";
import fs from "node:fs";
import fsp from "node:fs/promises";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { z } from "zod";
import {
  TY, FAST_TAIL, hm, pc, clean, parseHM, htype, pname, sname, label,
  slotTable, defDest, findHospital, findPlace, afterVisit, ranking, shifts, nearPharmacies,
} from "./core.js";

const HERE = path.dirname(fileURLToPath(import.meta.url));
const DIST_DIR = path.join(HERE, "dist");
const DATA_DIR = path.join(HERE, "..", "web", "data");
const FILES = ["hospitals", "stops", "places", "profiles", "labels", "pharmacies", "feeds"];
const D = Object.fromEntries(FILES.map((f) => [f, JSON.parse(fs.readFileSync(path.join(DATA_DIR, f + ".json"), "utf-8"))]));
const DEFAULT_H = D.hospitals.findIndex((h) => h.s === "三重県立総合医療センター");
const resourceUri = "ui://kaeri/mcp-app.html";
// prefersBorder false: the view draws its own card on a transparent background.
// resourceDomains: lets the host's font stylesheet (Anthropic Sans) load inside the sandbox; everything else is bundled.
const UI_META = { ui: { prefersBorder: false, csp: { resourceDomains: ["https://assets.claude.ai"] } } };

function resolve(args) {
  const notes = [];
  let h = findHospital(D, args.hospital);
  if (h == null) {
    if (args.hospital) notes.push(`「${args.hospital}」に合う病院が見つからないため、三重県立総合医療センターで計算しました（kaeri_list_hospitals で一覧を確認できます）。`);
    h = DEFAULT_H;
  }
  const H = D.hospitals[h];
  let pl = findPlace(D, H, args.stop);
  if (pl == null) {
    if (args.stop) notes.push(`「${args.stop}」へ直通の便がないため、${pname(D, defDest(D, H))}で計算しました。`);
    pl = defDest(D, H);
  }
  const tf = args.checkout_minutes ?? 30;
  return {
    h, pl, notes, tf,
    view: args.view ?? (args.finished_at ? "kyou" : "yoyaku"),
    mode: args.pay_later ? "fast" : "full",
    slot: parseHM(args.slot),
    ft: parseHM(args.finished_at) ?? 690,
    ty: htype(H),
  };
}

function summary(sel) {
  const H = D.hospitals[sel.h], dn = pname(D, sel.pl);
  const tail = sel.mode === "fast" ? FAST_TAIL : sel.tf;
  const T = slotTable(D, H, sel.pl, sel.ty, tail);
  const last = T.a[T.a.length - 1];
  const out = [...sel.notes];
  out.push(`${clean(H.s)}（病床${H.b}、待ち時間は${TY[sel.ty].n}の全国分布）→ ${dn}：平日の直通 ${T.a.length}便、最終 ${hm(last.dep)}発。`);
  out.push(`診察後に病院を出るまで${tail}分（${sel.mode === "fast" ? "後払い・薬は帰り道" : "会計と薬を病院で"}）として計算。`);
  // the recommendation stays inside the outpatient reception hours listed in 医療情報ネット (see inHours in core.js)
  const rec = T.bestIn || T.best;
  if (rec) out.push(`おすすめの予約（外来の受付時間の中で、15分以内に乗れる見込みがいちばん高い）：${hm(rec.S)}（${pc(rec.r.p15)}、停留所で平均${Math.round(rec.r.ew)}分）。`);
  if (rec && T.best && T.best.S !== rec.S && T.best.r.p15 > rec.r.p15 + 0.005) out.push(`受付時間の外では ${hm(T.best.S)} がいちばん高い（${pc(T.best.r.p15)}）。予約制の診療科で予約できる場合の参考。`);
  out.push("予約枠ごと（15分以内に乗れる見込み／停留所での平均の待ち／いちばん乗りそうな便）：");
  for (const { S, r, open } of T.R) {
    const top = [...r.by.entries()].sort((x, y) => y[1] - x[1])[0];
    out.push(`- ${hm(S)}　${pc(r.p15)}／${isNaN(r.ew) ? "—" : Math.round(r.ew) + "分"}／${top ? hm(top[0].dep) + "発（" + hm(top[0].arr) + "着）" : "便なし"}${r.none > 0.05 ? "／帰りの便がない " + pc(r.none) : ""}${open ? "" : "／受付時間の外"}`);
  }
  if (sel.view === "kyou" || sel.ft !== 690) {
    const sc = afterVisit(D, H, sel.pl, sel.ft, sel.tf);
    out.push(`診察が${hm(sel.ft)}に終わった場合：`);
    for (const x of sc) out.push(`- ${x.n}（${x.t}分）：${x.best ? hm(x.best.dep) + "発（" + sname(D, x.best.bs) + "）→ " + hm(x.best.arr) + "着" : "直通の便なし"}`);
    const arr = sc[1].best ? sc[1].best.arr : null;
    const ph = nearPharmacies(D, sel.pl, arr, 5).filter((p) => p.open);
    if (arr != null) out.push(ph.length ? `${dn}から600 m 以内で着く頃に開いている薬局：${ph.map((p) => p.name + "（" + p.d + " m）").join("、")}` : `${dn}から600 m 以内に、着く頃に開いている薬局は見つかりません。`);
  }
  if (sel.view === "jigyosha") {
    const L = ranking(D, 660, 840);
    out.push(`事業者向け（病院を出る時刻が11〜14時に均等、いちばん便利な方面）：平均30分を超える病院 ${L.filter((x) => x.b.w > 30).length}/${L.length}か所。長い順：`);
    for (const x of L.slice(0, 8)) out.push(`- ${clean(x.h.s)}（${x.h.b}床）${pname(D, x.b.pl)}方面 平均${Math.round(x.b.w)}分、最長の空き${x.b.gap}分`);
    const me = L.find((x) => x.i === sel.h);
    const sh = me ? shifts(me.b, 660, 840) : [];
    if (sh.length) { const m = sh[0], l = label(D, m.t.li); out.push(`${clean(H.s)}：${hm(m.t.dep)}発（${l.org} ${l.route}）を${hm(m.t.dep + m.dd)}発にすると、平均の待ち ${Math.round(me.b.w)}分 → ${Math.round(m.w)}分。`); }
  }
  out.push("データ：医療情報ネット（2026年6月）、令和5年受療行動調査、GTFS-JP 三重県40フィード（平日 2026-12-16、CC BY 4.0）。近鉄・JR、病院の送迎バスは含みません。");
  return out.join("\n");
}

export function createServer() {
  const server = new McpServer({ name: "kaeri-binavi", version: "2.0.0" });

  server.registerTool(
    "kaeri_list_hospitals",
    {
      title: "通院の帰り便ナビ：病院の一覧",
      description: "通院の帰り便ナビで選べる三重県の病院（300 m 以内に平日の直通バスがある74か所）の名前と病床数を返す。",
      inputSchema: z.object({}),
    },
    async () => {
      const list = D.hospitals.filter((h) => h.t.length).map((h) => `${clean(h.s)}（${h.b}床）`);
      return { content: [{ type: "text", text: list.join("\n") }] };
    },
  );

  registerAppTool(
    server,
    "kaeri_plan",
    {
      title: "通院の帰り便ナビ",
      description:
        "三重県の病院への通院で、予約の時刻ごとに帰りのバスに乗れる見込みを出し、画面で見せる。予約の時間を選ぶ（yoyaku）、診察が終わった後の帰り方と帰り道の薬局（kyou）、バス事業者向けの待ち時間ランキングと1便ずらし（jigyosha）の3つの画面がある。病院名・停留所名は一部でよい。画面はチャットの中に要点だけの小さいカードで出て、利用者が「くわしく見る」を押すと全画面で開く。病院や停留所を変えたいと言われたら、この道具をもう一度呼ぶ。",
      inputSchema: z.object({
        hospital: z.string().optional().describe("病院名（一部でよい）。例：三重県立総合医療センター"),
        stop: z.string().optional().describe("降りる停留所（家の最寄り）。例：近鉄四日市"),
        view: z.enum(["yoyaku", "kyou", "jigyosha"]).optional().describe("最初に開く画面"),
        slot: z.string().optional().describe("気になる予約の時刻（HH:MM）"),
        finished_at: z.string().optional().describe("診察が終わった（終わりそうな）時刻（HH:MM）"),
        pay_later: z.boolean().optional().describe("後払いにして薬を帰り道で受け取る場合は true"),
        checkout_minutes: z.number().int().min(5).max(120).optional().describe("会計と薬を病院で済ませるのにかかる分。初期値30"),
      }),
      _meta: { ui: { resourceUri } },
    },
    async (args) => {
      const sel = resolve(args || {});
      const text = summary(sel);
      const { notes, ...pick } = sel;
      return {
        content: [{ type: "text", text }],
        structuredContent: { ...pick, hospital: clean(D.hospitals[sel.h].s), stop: pname(D, sel.pl) },
      };
    },
  );

  registerAppResource(server, "通院の帰り便ナビ", resourceUri, { mimeType: RESOURCE_MIME_TYPE, description: "通院の帰り便ナビの画面（チャットの中のカードと全画面）", _meta: UI_META }, async () => {
    const html = await fsp.readFile(path.join(DIST_DIR, "mcp-app.html"), "utf-8");
    return { contents: [{ uri: resourceUri, mimeType: RESOURCE_MIME_TYPE, text: html, _meta: UI_META }] };
  });

  return server;
}
