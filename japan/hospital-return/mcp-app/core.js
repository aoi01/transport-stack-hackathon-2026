// 通院の帰り便ナビ: shared calculations for the MCP server (Node) and the view (browser).
// D = { hospitals, stops, places, profiles, labels, pharmacies, feeds } as written by scripts/build_data.py.

// 令和5年受療行動調査（外来）「診察等までの待ち時間」の病院の種類別の割合（%）: <15, 15-30, 30-60, 60-90, 90-120 分
export const TY = {
  tokutei: { n: "特定機能病院", w: [23.1, 21.2, 21.5, 12.9, 8.8] },
  dai: { n: "大病院（500床以上）", w: [22.7, 23.1, 22.2, 12.2, 8.2] },
  chu: { n: "中病院（100〜499床）", w: [27.9, 24.9, 20.5, 10.6, 6.3] },
  sho: { n: "小病院（20〜99床）", w: [30.0, 26.6, 20.6, 9.1, 5.3] },
};
export const SLOTS = Array.from({ length: 16 }, (_, i) => 510 + i * 30); // 8:30 .. 16:00
export const FAST_TAIL = 5; // 後払い・薬は帰り道

export const hm = (m) => {
  m = Math.round(m);
  const h = Math.floor(m / 60), x = ((m % 60) + 60) % 60;
  return h + ":" + String(x).padStart(2, "0");
};
export const pc = (p) => Math.round(p * 100) + "%";
export const parseHM = (s) => {
  const m = /^(\d{1,2})[:：時](\d{2})/.exec(String(s || "").trim());
  return m ? +m[1] * 60 + +m[2] : null;
};
export const clean = (s) => String(s || "").replace(/　/g, " ").trim();

function binsPMF(bins, len) {
  const a = new Float64Array(len);
  let t = 0;
  for (const [x, y, p] of bins) {
    t += p;
    for (let m = x; m < y; m++) a[m] += p / (y - x);
  }
  for (let i = 0; i < len; i++) a[i] /= t;
  return a;
}
// 同調査の診察時間: <5, 5-10, 10-20, 20-30, 30分以上（30〜45分に均等）
const CONS = binsPMF([[0, 5, 28.1], [5, 10, 40.9], [10, 20, 15.0], [20, 30, 6.6], [30, 45, 4.0]], 45);
const convC = {};
// 予約時刻から「診察が終わる」までの分布（待ち + 診察）。2〜3時間と3時間以上は総数の比 3.6:1.6 で分け、不詳は除いて割り直す
export function inHosp(t) {
  if (convC[t]) return convC[t];
  const w = TY[t].w;
  const rem = 100 - w.reduce((a, b) => a + b, 0);
  const W = binsPMF([[0, 15, w[0]], [15, 30, w[1]], [30, 60, w[2]], [60, 90, w[3]], [90, 120, w[4]], [120, 180, (rem * 3.6) / 9.6], [180, 240, (rem * 1.6) / 9.6]], 240);
  const o = new Float64Array(285);
  for (let i = 0; i < 240; i++) {
    if (!W[i]) continue;
    for (let j = 0; j < 45; j++) o[i + j] += W[i] * CONS[j];
  }
  return (convC[t] = o);
}
export function htype(h) {
  if (h.s.includes("三重大学病院")) return "tokutei";
  if (h.b >= 500) return "dai";
  if (h.b >= 100) return "chu";
  return "sho";
}
export function dist(a, b, c, d) {
  const r = Math.PI / 180;
  const x = (d - b) * r * Math.cos(((a + c) / 2) * r), y = (c - a) * r;
  return Math.sqrt(x * x + y * y) * 6371000;
}
// 乗り場まで歩く時間: 建物を出るのに2分 + 直線距離を毎分50 m
export function walkMap(h) {
  if (!h._w) h._w = new Map(h.near.map(([s, d]) => [s, Math.round(2 + d / 50)]));
  return h._w;
}
export const pname = (D, pl) => D.places[pl][0];
export const sname = (D, s) => D.stops[s][0];
export function label(D, li) {
  const l = D.labels[li], f = D.feeds[l[0]];
  return { org: f[0], route: clean(l[2] || l[1] || ""), hs: clean(l[3] || "") };
}

// 降りる停留所（place）ごとの直通便。lv = 病院を出る締め切り（発車 - 歩く時間）, sb = それ以降でいちばん早く着く便
export function dests(D, h) {
  if (h._d) return h._d;
  const m = new Map(), W = walkMap(h);
  for (const [bs, dep, pi, li] of h.t) {
    const p = D.profiles[pi], seen = new Set(), w = W.get(bs) ?? 5;
    for (let k = 0; k < p.length; k += 2) {
      const pl = D.stops[p[k]][4];
      if (seen.has(pl)) continue;
      seen.add(pl);
      let a = m.get(pl);
      if (!a) m.set(pl, (a = []));
      a.push({ dep, arr: dep + p[k + 1], bs, li, w, lv: dep - w });
    }
  }
  for (const a of m.values()) {
    a.sort((x, y) => x.lv - y.lv || x.arr - y.arr);
    let b = a.length - 1;
    for (let i = a.length - 1; i >= 0; i--) {
      if (a[i].arr <= a[b].arr) b = i;
      a[i].sb = b;
    }
  }
  return (h._d = m);
}
export function lb(a, x) {
  let lo = 0, hi = a.length;
  while (lo < hi) {
    const m = (lo + hi) >> 1;
    if (a[m].lv < x) lo = m + 1;
    else hi = m;
  }
  return lo;
}
function lbn(a, x) {
  let lo = 0, hi = a.length;
  while (lo < hi) {
    const m = (lo + hi) >> 1;
    if (a[m] < x) lo = m + 1;
    else hi = m;
  }
  return lo;
}
// 予約時刻 S、病院を出るまでの追加時間 tail で、どの便に乗るか・停留所で何分待つかの分布
export function evalSlot(S, tail, a, pmf) {
  const r = { none: 0, ew: 0, pc: 0, p15: 0, by: new Map(), q80: null };
  const ar = [];
  for (let k = 0; k < pmf.length; k++) {
    const p = pmf[k];
    if (p < 1e-7) continue;
    const L = S + k + tail, i = lb(a, L);
    if (i >= a.length) { r.none += p; continue; }
    const b = a[a[i].sb], w = b.lv - L;
    r.ew += p * w; r.pc += p;
    if (w <= 15) r.p15 += p;
    r.by.set(b, (r.by.get(b) || 0) + p);
    ar.push([b.arr, p]);
  }
  r.ew = r.pc ? r.ew / r.pc : NaN;
  ar.sort((x, y) => x[0] - y[0]);
  let c = 0;
  for (const [t, p] of ar) { c += p; if (c >= 0.8) { r.q80 = t; break; } }
  return r;
}
export function bestSlot(R) {
  return R.filter((x) => x.r.pc > 0.5).sort((x, y) => y.r.p15 - x.r.p15 || x.r.ew - y.r.ew)[0] || null;
}
// 医療情報ネットの外来受付時間に入っている予約枠か。s1 = 受付開始、r1 = 午前の受付終了、pm = 午後の受付の有無
// （午後の終了時刻はデータにないので、pm = 1 なら午後はすべて受付時間内として扱う）
export function inHours(h, S) {
  if (h.s1 != null && S < h.s1) return false;
  if (h.r1 != null && h.pm === 0 && S > h.r1) return false;
  return true;
}
// best = 全枠でいちばん乗りやすい枠、bestIn / worstIn = 受付時間内に限った場合（画面のおすすめは bestIn を先に使う）
export function slotTable(D, h, pl, ty, tail) {
  const a = dests(D, h).get(pl);
  if (!a) return null;
  const pmf = inHosp(ty);
  const R = SLOTS.map((S) => ({ S, r: evalSlot(S, tail, a, pmf), open: inHours(h, S) }));
  const worstOf = (L) => L.filter((x) => x.r.pc > 0.5).sort((x, y) => x.r.p15 - y.r.p15 || y.r.ew - x.r.ew)[0] || null;
  const inH = R.filter((x) => x.open);
  return { a, R, best: bestSlot(R), worst: worstOf(R), bestIn: bestSlot(inH), worstIn: worstOf(inH) };
}
// グラフ用: 予約 S のとき「のりばに着く時刻」を step 分ごとに集計し、その時刻に着いたら乗る便（発車時刻）ごとに分ける
export function arrivalBins(a, S, tail, pmf, step = 5) {
  const cnt = new Map();
  for (const x of a) cnt.set(x.w, (cnt.get(x.w) || 0) + 1);
  const walk = a.length ? [...cnt.entries()].sort((x, y) => y[1] - x[1])[0][0] : 5; // いちばん多い乗り場までの歩き
  const bins = new Map();
  for (let k = 0; k < pmf.length; k++) {
    const p = pmf[k];
    if (p < 1e-7) continue;
    const L = S + k + tail, i = lb(a, L);
    const dep = i < a.length ? a[a[i].sb].dep : null;
    const t = Math.floor((L + walk) / step) * step;
    let b = bins.get(t);
    if (!b) bins.set(t, (b = { t, p: 0, by: new Map() }));
    b.p += p;
    b.by.set(dep, (b.by.get(dep) || 0) + p);
  }
  return { walk, step, bins: [...bins.values()].sort((x, y) => x.t - y.t) };
}
// 時刻表（時ごとの分）: [{ h: 9, trips: [便...] }, ...]。便のない時間も行として残す
export function hourTable(a) {
  const seen = new Set(), rows = new Map();
  for (const t of a.slice().sort((x, y) => x.dep - y.dep)) {
    if (seen.has(t.dep)) continue;
    seen.add(t.dep);
    const h = Math.floor(t.dep / 60);
    if (!rows.has(h)) rows.set(h, []);
    rows.get(h).push(t);
  }
  if (!rows.size) return [];
  const hs = [...rows.keys()], out = [];
  for (let h = Math.min(...hs); h <= Math.max(...hs); h++) out.push({ h, trips: rows.get(h) || [] });
  return out;
}
export function destList(D, h) {
  return [...dests(D, h).entries()].map(([pl, a]) => {
    const ride = a.reduce((s, x) => s + (x.arr - x.dep), 0) / a.length;
    return { pl, n: a.length, ride, score: (pname(D, pl).includes("駅") ? 1000 : 0) + a.length * 10 + Math.min(ride, 60) / 60 };
  });
}
// 初期の降りる停留所: いちばん多い行き先表示と同じ名前の停留所
export function defDest(D, h) {
  const L = destList(D, h), c = new Map();
  for (const t of h.t) {
    const hs = (D.labels[t[3]][3] || "").replace(/^[0-9A-Za-z\-]+\s*/, "").replace(/(行き?|行)$/, "").trim();
    if (hs) c.set(hs, (c.get(hs) || 0) + 1);
  }
  for (const [hs] of [...c.entries()].sort((x, y) => y[1] - x[1])) {
    const m = L.filter((x) => pname(D, x.pl) === hs);
    if (m.length) return m.sort((x, y) => y.n - x.n)[0].pl;
  }
  return L.sort((a, b) => b.score - a.score)[0].pl;
}
const norm = (s) => clean(s).replace(/\s+/g, "").replace(/[（(].*?[）)]/g, "");
export function findHospital(D, q) {
  const list = D.hospitals.map((h, i) => ({ h, i })).filter((x) => x.h.t.length);
  if (q == null || q === "") return null;
  if (typeof q === "number" || /^\d+$/.test(String(q))) { const i = +q; return D.hospitals[i] && D.hospitals[i].t.length ? i : null; }
  const n = norm(q);
  const hit = list.find((x) => norm(x.h.s) === n) || list.find((x) => norm(x.h.s).includes(n) || norm(x.h.n).includes(n)) || list.find((x) => n.includes(norm(x.h.s)));
  return hit ? hit.i : null;
}
export function findPlace(D, h, q) {
  if (q == null || q === "") return null;
  const L = destList(D, h).sort((a, b) => b.n - a.n);
  const n = norm(q).replace(/駅$/, "");
  const hit = L.find((x) => norm(pname(D, x.pl)) === norm(q)) || L.find((x) => norm(pname(D, x.pl)).includes(n)) || L.find((x) => n.includes(norm(pname(D, x.pl))));
  return hit ? hit.pl : null;
}
export function nextTrips(a, L, n) {
  const i = lb(a, L);
  if (i >= a.length) return [];
  const out = [a[a[i].sb]];
  for (let j = i; j < a.length && out.length < n; j++) if (!out.includes(a[j])) out.push(a[j]);
  return out.sort((x, y) => x.dep - y.dep);
}
// 診察が終わった時刻 F から: A 会計と薬を病院で（tfull 分）, B 後払い・薬は帰り道（5分）
// seg = 行程の内訳（分）: pay 会計など → walk 乗り場まで歩く → wait 乗り場で待つ → ride 乗っている
export function afterVisit(D, h, pl, F, tfull) {
  const a = dests(D, h).get(pl) || [];
  return [
    { k: "a", t: tfull, n: "会計と薬を病院で済ませる" },
    { k: "b", t: FAST_TAIL, n: "後払いにして、薬は帰り道で受け取る" },
  ].map((x) => {
    const L = F + x.t, i = lb(a, L);
    const best = i < a.length ? a[a[i].sb] : null;
    const seg = best ? { pay: x.t, walk: best.w, wait: best.lv - L, ride: best.arr - best.dep } : null;
    return { ...x, L, best, seg, list: nextTrips(a, L, 3) };
  });
}
const mergeBands = (bs) => {
  const o = [];
  for (const [s, e] of (bs || []).slice().sort((x, y) => x[0] - y[0])) {
    const l = o[o.length - 1];
    if (l && s <= l[1]) l[1] = Math.max(l[1], e);
    else o.push([s, e]);
  }
  return o;
};
// 降りる停留所から 600 m 以内の薬局と、着いた頃に（あと10分以上）開いているか（水曜の営業時間）
export function nearPharmacies(D, pl, arr, max = 8) {
  const P = D.places[pl];
  return D.pharmacies
    .map((p) => ({ p, d: Math.round(dist(P[1], P[2], p[2], p[3])) }))
    .filter((x) => x.d <= 600)
    .sort((x, y) => x.d - y.d)
    .slice(0, max)
    .map(({ p, d }) => {
      const wk = mergeBands(p[4]);
      const at = arr != null ? arr + Math.round(d / 60) : null;
      return { name: clean(p[0]), addr: p[1], d, wk, at, open: at != null && wk.some(([s, e]) => s <= at && at + 10 <= e) };
    });
}

// 事業者向け: 最初に止まる停留所（place）が同じ便のまとまり＝方面
export function groups(D, h) {
  if (h._g) return h._g;
  const g = new Map(), W = walkMap(h);
  for (const [bs, dep, pi, li] of h.t) {
    const pl = D.stops[D.profiles[pi][0]][4];
    let a = g.get(pl);
    if (!a) g.set(pl, (a = []));
    a.push({ dep, lv: dep - (W.get(bs) ?? 5), bs, li });
  }
  for (const a of g.values()) a.sort((x, y) => x.lv - y.lv);
  return (h._g = g);
}
// 病院を出る時刻が [A,B) に均等に散らばるときの平均の待ち（分、上限240）
export function avgW(lv, A, B) {
  let s = 0;
  for (let L = A; L < B; L++) { const i = lbn(lv, L); s += i < lv.length ? Math.min(lv[i] - L, 240) : 240; }
  return s / (B - A);
}
export function maxGap(dep, A, B) {
  const x = [A, ...dep.filter((t) => t > A && t < B), B];
  let g = 0;
  for (let i = 1; i < x.length; i++) g = Math.max(g, x[i] - x[i - 1]);
  return g;
}
export function hospStat(D, h, A, B) {
  let best = null;
  for (const [pl, a] of groups(D, h)) {
    const lv = a.map((x) => x.lv), w = avgW(lv, A, B);
    if (!best || w < best.w) best = { pl, a, w, lv };
  }
  best.n = best.a.filter((x) => x.lv >= A && x.lv < B).length;
  best.gap = maxGap(best.a.map((x) => x.dep), A - 30, B + 60);
  return best;
}
// 1便ずらし: 10〜15時発の便を1本だけ ±60分（5分刻み）動かしたときの平均の待ち
export function shifts(b, A, B) {
  const out = [];
  for (let i = 0; i < b.a.length; i++) {
    const t = b.a[i];
    if (t.dep < 600 || t.dep > 900) continue;
    let bestD = null;
    for (let dd = -60; dd <= 60; dd += 5) {
      if (!dd) continue;
      const lv = b.lv.slice();
      lv[i] += dd;
      lv.sort((x, y) => x - y);
      const w = avgW(lv, A, B);
      if (!bestD || w < bestD.w) bestD = { dd, w };
    }
    if (bestD && bestD.w < b.w - 2) out.push({ t, ...bestD });
  }
  return out.sort((x, y) => x.w - y.w).slice(0, 3);
}
export function ranking(D, A, B) {
  return D.hospitals
    .map((h, i) => ({ h, i }))
    .filter((x) => x.h.t.length)
    .map((x) => ({ ...x, b: hospStat(D, x.h, A, B) }))
    .sort((x, y) => y.b.w - x.b.w);
}
