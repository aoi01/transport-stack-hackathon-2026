// 「部活のあと帰れるか」（ペルソナ4）の試算。熊本県 GTFS（平日 2026-12-16）と終演時刻アラートのモデル（core.js）を使う。
// 学校の位置 = 名前に「高校」が入る停留所（同名は平均位置。グラウンド・大学は除く）。
// 学校を 17:00 / 18:00 / 18:30 / 19:00 に出て、家（500m メッシュ、1km 以内の停留所）までバス・市電・電鉄で帰れる人口の割合を、
// 学校から 3〜20km に住む人（1km 以内に停留所がある人。GTFS にない鉄道（JR など）の駅から 1km 以内の地区は除く）で数える。
// 朝の通学は、手元の GTFS が 16 時以降の便しか持たないので計算しない。
// 使い方: node school_evening.mjs ../event-return/web
import fs from "node:fs";
import path from "node:path";
import { pathToFileURL } from "node:url";
const dir = process.argv[2];
const core = await import(pathToFileURL(path.resolve(dir, "core.js")).href);
const load = (f) => JSON.parse(fs.readFileSync(path.join(dir, "data", f), "utf8"));
const D = { mesh: load("mesh.json"), net: load("net.json"), venues: load("venues.json"), meta: load("meta.json") };
const P = core.prep(D), S = D.net.stops, M = D.mesh.rows;
const ZMIN = 3000, ZMAX = 20000, TIMES = [1020, 1080, 1110, 1140]; // 17:00, 18:00, 18:30, 19:00

const byName = new Map();
S.forEach((s, i) => {
  if (!/高校/.test(s[0]) || /グラウンド|大学/.test(s[0])) return;
  const a = byName.get(s[0]) || [];
  a.push(i);
  byName.set(s[0], a);
});
const out = [];
[...byName].forEach(([name, ids], k) => {
  const lat = ids.reduce((x, i) => x + S[i][1], 0) / ids.length, lon = ids.reduce((x, i) => x + S[i][2], 0) / ids.length;
  const vid = "school" + k;
  D.venues.push({ id: vid, name, lat, lon, clear: 1 });
  const Z = core.venueDay(D, vid, 1); // Z.LDm[i] = メッシュ i に帰れる、学校を出る最終の時刻（分）
  let pop = 0, muni = null, best = Infinity;
  const ok = TIMES.map(() => 0);
  for (let i = 0; i < M.length; i++) {
    const m = M[i], d = core.dist(lat, lon, m[0], m[1]);
    if (d < best) { best = d; muni = D.mesh.munis[m[3]]; }
    if (d <= ZMIN || d > ZMAX || P.ms[i] === P.ms[i + 1]) continue;
    const E = Z.LDm[i];
    if (m[4]) continue; // GTFS にない鉄道の駅から 1km 以内（鉄道で帰れるかもしれない）
    pop += m[2];
    TIMES.forEach((t, j) => { if (E >= t) ok[j] += m[2]; });
  }
  out.push({ name, muni, pop: Math.round(pop), share: ok.map((v) => v / pop) });
});
const pc = (x) => Math.round(x * 100) + "%";
const med = (arr, j) => { const v = arr.map((o) => o.share[j]).sort((a, b) => a - b); return v[Math.floor(v.length / 2)]; };
const city = out.filter((o) => o.muni && o.muni.startsWith("熊本市")), rest = out.filter((o) => !(o.muni && o.muni.startsWith("熊本市")));
console.log("学校を出る時刻: 17:00 / 18:00 / 18:30 / 19:00");
for (const [label, arr] of [["熊本市内", city], ["熊本市外", rest], ["全体", out]]) console.log(`${label} ${arr.length}校（中央値）:`, TIMES.map((_, j) => pc(med(arr, j))).join(" / "));
console.log("18:30 に出て半分も帰れない学校:", out.filter((o) => o.share[2] < 0.5).length, "/", out.length);
for (const o of out.sort((a, b) => b.pop - a.pop)) console.log(" ", o.name, `（${o.muni}）`, o.share.map(pc).join(" / "));
