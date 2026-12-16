// 「減便の順番」（ペルソナ6）の試算。熊本県 GTFS（平日 2026-12-16）と終演時刻アラートのモデル（core.js）を使う。
// 熊本市中心（通町筋・桜町バスターミナルの停留所の平均位置から 400m 以内の停留所）を 19:00〜24:30 に出て、
// 家（500m メッシュ、1km 以内の停留所）まで帰れる「最終の出発時刻」をメッシュごとに求める。
// 便を外したときの害 = 最終の出発時刻が 30 分以上早まる（または帰れなくなる）人口。中心から 2km 以内の人は数えない。
// あわせて、5 分おきに中心を出たときの、家の近くに着く時刻の遅れの平均（1 回 60 分で打ち切り）も出す。
// 候補 = 中心の停留所を 19:00 以降に出て、中心から 3km 以上先で終わる便（中心へ向かう便は除く）。
// 乗っている人数と席の数は見ていない。
// 使い方: node cut_order.mjs ../event-return/web
import fs from "node:fs";
import path from "node:path";
import { pathToFileURL } from "node:url";
const dir = process.argv[2];
const core = await import(pathToFileURL(path.resolve(dir, "core.js")).href);
const load = (f) => JSON.parse(fs.readFileSync(path.join(dir, "data", f), "utf8"));
const D = { mesh: load("mesh.json"), net: load("net.json"), venues: load("venues.json"), meta: load("meta.json") };
const P = core.prep(D), Y = core.day(D, 1), S = D.net.stops, M = D.mesh.rows, C = Y.C;
const INF = 1e9, n = S.length, T0 = 1140, T1 = 1470, STEP = 5, NT = Math.floor((T1 - T0) / STEP) + 1;

const hub = S.filter((s) => /^通町筋$|桜町バスターミナル/.test(s[0]));
const la = hub.reduce((a, s) => a + s[1], 0) / hub.length, lo = hub.reduce((a, s) => a + s[2], 0) / hub.length;
const src = P.near(la, lo, 400).map(([s, d]) => [s, (d * 1.25) / 60]);

// 最早到着の Connection Scan（skip の便は使わない）
const arr = new Float64Array(n), isSrc = new Uint8Array(n), tok = new Uint8Array(Y.nTrips);
function scan(t0, skip) {
  arr.fill(INF); isSrc.fill(0); tok.fill(0);
  for (const [s, w] of src) { const a = t0 + w; if (a < arr[s]) { arr[s] = a; isSrc[s] = 1; } }
  let i = 0, hi = Y.nc;
  while (i < hi) { const m = (i + hi) >> 1; if (C.d[m] < t0) i = m + 1; else hi = m; }
  for (; i < Y.nc; i++) {
    const r = C.r[i];
    if (skip && skip.has(r)) continue;
    if (!tok[r]) { const f = C.f[i]; if (arr[f] + (isSrc[f] ? 0 : 1) > C.d[i]) continue; tok[r] = 1; }
    const to = C.t[i], a = C.a[i];
    if (a < arr[to]) {
      arr[to] = a; isSrc[to] = 0;
      for (let k = P.fs[to]; k < P.fs[to + 1]; k++) { const nb = P.fnb[k], b = a + P.fw[k]; if (b < arr[nb]) { arr[nb] = b; isSrc[nb] = 0; } }
    }
  }
}
// メッシュごとの最終出発時刻 LDm と、REL のメッシュの到着時刻（rec があれば記録、なければ BASE との差を delay に足す）
let REL = null, BASE = null;
function evaluate(skip, rec) {
  const LD = new Float64Array(n).fill(-INF);
  let delay = 0;
  for (let k = 0, t = T0; t <= T1; t += STEP, k++) {
    scan(t, skip);
    for (let s = 0; s < n; s++) if (arr[s] < INF) LD[s] = t;
    if (!REL) continue;
    for (let j = 0; j < REL.length; j++) {
      const i = REL[j];
      let best = INF;
      for (let q = P.ms[i]; q < P.ms[i + 1]; q++) { const v = arr[P.mnb[q]] + P.mw[q]; if (v < best) best = v; }
      if (rec) rec[k * REL.length + j] = best;
      else { const b = BASE[k * REL.length + j]; if (b < INF) delay += M[i][2] * Math.min(best - b, 60); }
    }
  }
  const LDm = new Float64Array(M.length).fill(-INF);
  for (let i = 0; i < M.length; i++) for (let q = P.ms[i]; q < P.ms[i + 1]; q++) { const v = LD[P.mnb[q]]; if (v > LDm[i]) LDm[i] = v; }
  return { LDm, delay };
}
const base = evaluate(null).LDm;
const near = new Uint8Array(M.length);
for (let i = 0; i < M.length; i++) near[i] = core.dist(la, lo, M[i][0], M[i][1]) <= 2000 ? 1 : 0;
REL = [];
for (let i = 0; i < M.length; i++) if (!near[i] && base[i] >= T0 && M[i][2] > 0) REL.push(i);
const popRel = REL.reduce((a, i) => a + M[i][2], 0);
BASE = new Float64Array(NT * REL.length).fill(INF);
evaluate(null, BASE);
function harm(skip) {
  const { LDm, delay } = evaluate(skip);
  let p30 = 0, lost = 0;
  for (const i of REL) {
    const after = LDm[i] < T0 ? T0 - 60 : LDm[i];
    if (base[i] - after >= 30) p30 += M[i][2];
    if (LDm[i] < T0) lost += M[i][2];
  }
  return { p30, lost, delay: delay / NT / popRel };
}
console.log("19:00 に中心を出れば帰れる人（中心から2km以内を除く）:", Math.round(popRel));

const srcSet = new Set(src.map(([s]) => s)), cands = [];
Y.tStops.forEach((st, ti) => {
  const last = st[st.length - 1];
  if (core.dist(la, lo, S[last][1], S[last][2]) < 3000) return;
  for (let i = 0; i < st.length - 1; i++) {
    if (!srcSet.has(st[i])) continue;
    if (st.length - i < 4) break;
    const dep = Y.tTimes[ti][i];
    if (dep >= T0) cands.push({ ti, dep, dur: Y.tTimes[ti][st.length - 1] - dep, head: D.net.heads[Y.tHead[ti]], route: D.net.routes[Y.tRoute[ti]][0] });
    break;
  }
});
for (const c of cands) Object.assign(c, harm(new Set([c.ti])));
cands.sort((a, b) => a.p30 - b.p30 || a.delay - b.delay);
console.log("候補の便:", cands.length, " 1本だけ外しても30分以上早まる人がいない便:", cands.filter((c) => c.p30 === 0).length);
console.log("1本で影響が大きい便:");
for (const c of [...cands].sort((a, b) => b.p30 - a.p30).slice(0, 5)) console.log(" ", core.hm(c.dep), c.head, "30分以上早まる", Math.round(c.p30), "帰れなくなる", Math.round(c.lost));

const N = Math.round(cands.length * 0.1);
const lastOf = new Map();
for (const c of cands) { const k = c.route + "|" + c.head, v = lastOf.get(k); if (!v || c.dep > v.dep) lastOf.set(k, c); }
const naive = [...lastOf.values()].sort((a, b) => b.dep - a.dep).slice(0, N);
const budget = naive.reduce((a, c) => a + c.dur, 0);
const pick = (list) => { const out = []; let acc = 0; for (const c of list) { if (acc >= budget) break; out.push(c); acc += c.dur; } return out; };
const rows = [
  ["路線ごとの最終便から", naive],
  ["害の小さい順", pick(cands)],
  ["21時以降の便だけから、害の小さい順", pick(cands.filter((c) => c.dep >= 1260))],
];
for (const [label, list] of rows) {
  const h = harm(new Set(list.map((c) => c.ti)));
  console.log(`${label}: ${list.length}便・${list.reduce((a, c) => a + c.dur, 0)}分 -> 30分以上早まる ${Math.round(h.p30)}人、帰れなくなる ${Math.round(h.lost)}人、着く時刻の遅れ 平均${h.delay.toFixed(2)}分`);
}
