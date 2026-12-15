// 終演時刻アラート（熊本県 POC）の計算。ブラウザ（web/index.html）と MCP サーバー（mcp-app/server.js）の両方で使う。
//
// 考え方
// - 客は終演時刻 E から E+X 分（退場にかかる時間）のあいだに、均等に会場を出る。
// - 会場から 800m 以内の停留所まで歩き（毎分60m、道なり係数1.25）、GTFS の便（バス・市電・熊本電鉄）を乗り継いで、
//   家（500m メッシュの中心）から 1,000m 以内の停留所に着ければ「帰れる」。会場から 2km 以内のメッシュは歩いて帰れるとみなす。
// - 会場を何時までに出れば家まで帰れるか（帰れる最終の退場時刻）を、退場時刻を5分刻みで動かした最早到着計算
//   （Connection Scan Algorithm）で停留所ごとに求め、メッシュごとにまとめる。
// - 客の住まいは、熊本県内で停留所から1km以内のメッシュの人口に比例するとみなす（会場からの距離で減らす設定もある）。
// - JR などオープンデータに時刻表がない鉄道の駅から 1km 以内のメッシュは、バス・市電・電鉄で帰れないときに
//   「鉄道なら帰れるかもしれない」として分けて数え、「帰れない」には入れない。

export const DAYS = [
  { bit: 1, key: "wd", label: "平日", date: "2026年12月16日（水）のダイヤ" },
  { bit: 2, key: "sa", label: "土曜", date: "2026年12月19日（土）のダイヤ" },
  { bit: 4, key: "su", label: "日曜・祝日", date: "2026年12月20日（日）のダイヤ" },
];
export const CAP = { 3: 60, 0: 70, 2: 200 }; // 1便で運べる人数の目安（バス・市電・電車）
export const MODE = { 3: "バス", 0: "市電", 2: "電車" };
export const VENUE_R = 800; // 会場から歩く停留所の範囲（m）
export const EGRESS_R = 1000; // 家の最寄りとみなす停留所の範囲（m）
export const WALK_HOME = 2000; // 会場からこの距離のメッシュは歩いて帰れる
export const FOOT_R = 250; // 乗り換えで歩く範囲（m）
export const GRID_FROM = 900, GRID_TO = 1530, GRID_STEP = 5; // 退場時刻 15:00〜25:30 を5分刻み
export const BASE_T = 960; // 16時に会場を出れば公共交通で帰れる人を「公共交通で来うる客」とみなす
export const SLICES = 6; // 方面ごとの乗りたい人：退場時間を6つに分けて数える
const INF = 1e9;

export const hm = (m) => {
  if (m == null || !isFinite(m)) return "—";
  m = Math.round(m);
  return `${Math.floor(m / 60)}:${String(m % 60).padStart(2, "0")}`;
};
export const parseHM = (s) => {
  const m = String(s || "").match(/(\d{1,2})[:：時](\d{2})?/);
  return m ? +m[1] * 60 + +(m[2] || 0) : null;
};
export const pc = (x) => `${Math.round(x * 100)}%`;
export const r10 = (x) => (x >= 100 ? Math.round(x / 10) * 10 : Math.round(x));
export function dist(a, b, c, d) {
  const r = Math.PI / 180, x = (d - b) * r * Math.cos(((a + c) / 2) * r), y = (c - a) * r;
  return Math.sqrt(x * x + y * y) * 6371000;
}

// ---- 前処理（データを読んだあと1回） ----
export function prep(D) {
  if (D._p) return D._p;
  const S = D.net.stops, n = S.length, cell = 0.01;
  const grid = new Map();
  S.forEach((s, i) => {
    const k = Math.floor(s[1] / cell) * 100000 + Math.floor(s[2] / cell);
    let a = grid.get(k);
    if (!a) grid.set(k, (a = []));
    a.push(i);
  });
  const near = (la, lo, r) => {
    const out = [], ci = Math.floor(la / cell), cj = Math.floor(lo / cell), k = Math.ceil(r / 900);
    for (let di = -k; di <= k; di++) for (let dj = -k; dj <= k; dj++) {
      const a = grid.get((ci + di) * 100000 + cj + dj);
      if (!a) continue;
      for (const i of a) { const d = dist(la, lo, S[i][1], S[i][2]); if (d <= r) out.push([i, d]); }
    }
    return out;
  };
  // 乗り換えの徒歩（CSR）
  const fs = new Int32Array(n + 1), fnb = [], fw = [];
  for (let i = 0; i < n; i++) {
    fs[i] = fnb.length;
    for (const [j, d] of near(S[i][1], S[i][2], FOOT_R)) if (j !== i) { fnb.push(j); fw.push(1 + (d * 1.25) / 80); }
  }
  fs[n] = fnb.length;
  // メッシュ → 近い停留所（CSR）
  const M = D.mesh.rows, ms = new Int32Array(M.length + 1), mnb = [], mw = [];
  M.forEach((m, i) => {
    ms[i] = mnb.length;
    for (const [j, d] of near(m[0], m[1], EGRESS_R)) { mnb.push(j); mw.push((d * 1.25) / 80); }
  });
  ms[M.length] = mnb.length;
  D._p = { near, fs, fnb: Int32Array.from(fnb), fw: Float64Array.from(fw), ms, mnb: Int32Array.from(mnb), mw: Float64Array.from(mw), days: {}, venues: {} };
  return D._p;
}

// ---- 曜日ごとの便と接続 ----
export function day(D, bit) {
  const P = prep(D);
  if (P.days[bit]) return P.days[bit];
  const N = D.net, trips = [];
  for (const t of N.trips) if (t[2] & bit) trips.push(t);
  let nc = 0;
  for (const t of trips) nc += N.pats[t[3]].length - 1;
  const cf = new Int32Array(nc), ct = new Int32Array(nc), cd = new Float64Array(nc), ca = new Float64Array(nc), cr = new Int32Array(nc);
  const tHead = new Int32Array(trips.length), tType = new Int32Array(trips.length), tRoute = new Int32Array(trips.length);
  const tStops = [], tTimes = [];
  let k = 0;
  trips.forEach((t, ti) => {
    const st = N.pats[t[3]], pf = N.profs[t[5]], tm = [t[4]];
    for (const x of pf) tm.push(tm[tm.length - 1] + x);
    tHead[ti] = t[1]; tRoute[ti] = t[0]; tType[ti] = N.routes[t[0]][1];
    tStops.push(st); tTimes.push(tm);
    for (let i = 0; i < st.length - 1; i++) { cf[k] = st[i]; ct[k] = st[i + 1]; cd[k] = tm[i]; ca[k] = tm[i + 1]; cr[k] = ti; k++; }
  });
  const ord = Array.from({ length: nc }, (_, i) => i).sort((a, b) => cd[a] - cd[b] || ca[a] - ca[b]);
  const C = { f: new Int32Array(nc), t: new Int32Array(nc), d: new Float64Array(nc), a: new Float64Array(nc), r: new Int32Array(nc) };
  ord.forEach((o, i) => { C.f[i] = cf[o]; C.t[i] = ct[o]; C.d[i] = cd[o]; C.a[i] = ca[o]; C.r[i] = cr[o]; });
  P.days[bit] = { bit, nTrips: trips.length, nc, C, tHead, tType, tRoute, tStops, tTimes };
  return P.days[bit];
}

// ---- Connection Scan（最早到着、最初に乗った便を記録） ----
function scan(D, Y, src, t0, buf) {
  const P = D._p, n = D.net.stops.length, C = Y.C;
  const arr = buf.arr, lab = buf.lab, isSrc = buf.isSrc, tok = buf.tok;
  arr.fill(INF); lab.fill(-1); isSrc.fill(0); tok.fill(-2);
  for (const [s, w] of src) { const a = t0 + w; if (a < arr[s]) { arr[s] = a; isSrc[s] = 1; } }
  let lo = 0, hi = Y.nc;
  while (lo < hi) { const m = (lo + hi) >> 1; if (C.d[m] < t0) lo = m + 1; else hi = m; }
  for (let i = lo; i < Y.nc; i++) {
    const r = C.r[i];
    let L = tok[r];
    if (L === -2) {
      const f = C.f[i];
      if (arr[f] + (isSrc[f] ? 0 : 1) > C.d[i]) continue;
      L = tok[r] = isSrc[f] ? r : lab[f];
    }
    const to = C.t[i], a = C.a[i];
    if (a < arr[to]) {
      arr[to] = a; isSrc[to] = 0; lab[to] = L;
      for (let k = P.fs[to]; k < P.fs[to + 1]; k++) {
        const nb = P.fnb[k], b = a + P.fw[k];
        if (b < arr[nb]) { arr[nb] = b; isSrc[nb] = 0; lab[nb] = L; }
      }
    }
  }
  return buf;
}
function buffers(D, Y) {
  const n = D.net.stops.length;
  return { arr: new Float64Array(n), lab: new Int32Array(n), isSrc: new Uint8Array(n), tok: new Int32Array(Y.nTrips) };
}

// ---- 会場ごとの前計算：停留所とメッシュの「帰れる最終の退場時刻」 ----
export function venueDay(D, vid, bit) {
  const P = prep(D), key = vid + "|" + bit;
  if (P.venues[key]) return P.venues[key];
  const V = D.venues.find((v) => v.id === vid) || D.venues[0];
  const Y = day(D, bit), n = D.net.stops.length;
  const src = P.near(V.lat, V.lon, VENUE_R).map(([s, d]) => [s, (d * 1.25) / 60]);
  const buf = buffers(D, Y);
  const LDs = new Float64Array(n).fill(-INF);
  for (let t = GRID_FROM; t <= GRID_TO; t += GRID_STEP) {
    scan(D, Y, src, t, buf);
    let any = false;
    for (let s = 0; s < n; s++) if (buf.arr[s] < INF) { LDs[s] = t; any = true; }
    if (!any) break;
  }
  const M = D.mesh.rows, nm = M.length;
  const LDm = new Float64Array(nm).fill(-INF), base = new Uint8Array(nm), dv = new Float64Array(nm);
  for (let i = 0; i < nm; i++) {
    const m = M[i], d = dist(V.lat, V.lon, m[0], m[1]);
    dv[i] = d;
    if (d <= WALK_HOME) { LDm[i] = INF; base[i] = 2; continue; }
    for (let k = P.ms[i]; k < P.ms[i + 1]; k++) { const v = LDs[P.mnb[k]]; if (v > LDm[i]) LDm[i] = v; }
    if (LDm[i] >= BASE_T) base[i] = 1;
  }
  // 会場の乗り場から出る便（行き先ごと）
  const srcSet = new Map(src.map(([s, w]) => [s, w]));
  const deps = []; // [trip, stop, dep]
  Y.tStops.forEach((st, ti) => {
    for (let i = 0; i < st.length - 1; i++) if (srcSet.has(st[i])) { deps.push([ti, st[i], Y.tTimes[ti][i]]); break; }
  });
  deps.sort((a, b) => a[2] - b[2]);
  const depOf = new Map(deps.map(([ti, , dep]) => [ti, dep]));
  P.venues[key] = { V, Y, src, srcSet, LDs, LDm, base, dv, deps, depOf, buf };
  return P.venues[key];
}

// ---- 終演時刻を決めたときの結果 ----
// opt: { venue, day (bit), end (分), clear (分), attendees, share (0-1), spread: "all" | "near" }
export function evaluate(D, opt) {
  const V0 = D.venues.find((v) => v.id === opt.venue) || D.venues[0];
  const bit = opt.day || 1, E = opt.end ?? 1260, X = Math.max(1, opt.clear ?? V0.clear ?? 30);
  const A = opt.attendees ?? 5000, sh = opt.share ?? 0.3, NT = A * sh;
  const Z = venueDay(D, V0.id, bit), M = D.mesh.rows;
  const w = weights(D, Z, opt.spread);
  const W = w.total;
  const share = (e) => {
    let ng = 0, rail = 0;
    for (let i = 0; i < M.length; i++) {
      const wi = w.w[i]; if (!wi) continue;
      const f = missFrac(Z.LDm[i], e, X);
      if (f > 0) { if (M[i][4]) rail += wi * f; else ng += wi * f; }
    }
    return { ng: ng / W, rail: rail / W };
  };
  const now = share(E);
  const curve = [];
  for (let e = 960; e <= 1410; e += 5) { const s = share(e); curve.push([e, s.ng, s.rail]); }
  const safe5 = latestUnder(curve, 0.05), safe10 = latestUnder(curve, 0.1);
  // 市区町村ごと
  const byMuni = new Map();
  for (let i = 0; i < M.length; i++) {
    const wi = w.w[i]; if (!wi || M[i][4]) continue;
    const f = missFrac(Z.LDm[i], E, X); if (!f) continue;
    byMuni.set(M[i][3], (byMuni.get(M[i][3]) || 0) + wi * f);
  }
  const munis = [...byMuni].map(([mi, v]) => ({ name: D.mesh.munis[mi], people: (NT * v) / W })).sort((a, b) => b.people - a.people);
  // 方面ごとの需要と供給：退場時間をSLICES個に分け、それぞれの時刻に会場を出た人が
  // いちばん早く家の近くに着く行き方で最初に乗る便の行き先で数える
  const P = D._p, dem = new Map(), useDep = new Map(), depOf = Z.depOf;
  let walkers = 0;
  for (let j = 0; j < SLICES; j++) {
    const tj = E + (X * (j + 0.5)) / SLICES;
    scan(D, Z.Y, Z.src, tj, Z.buf);
    const arr = Z.buf.arr, lab = Z.buf.lab;
    for (let i = 0; i < M.length; i++) {
      const wi = w.w[i]; if (!wi) continue;
      if (Z.base[i] === 2) { walkers += wi / SLICES; continue; }
      let best = INF, bl = -1;
      for (let k = P.ms[i]; k < P.ms[i + 1]; k++) { const s = P.mnb[k], a = arr[s] + P.mw[k]; if (a < best) { best = a; bl = lab[s]; } }
      if (bl < 0 || best >= INF) continue;
      const key = dirKey(D, Z.Y, bl);
      dem.set(key, (dem.get(key) || 0) + wi / SLICES);
      const dp = depOf.get(bl);
      if (dp != null && dp > (useDep.get(key) || 0)) useDep.set(key, dp);
    }
  }
  const dirs = new Map();
  for (const [ti, s, dep] of Z.deps) {
    const key = dirKey(D, Z.Y, ti);
    let d = dirs.get(key);
    if (!d) dirs.set(key, (d = { key, head: D.net.heads[Z.Y.tHead[ti]], mode: MODE[Z.Y.tType[ti]] || "バス", stops: new Set(), win: 0, seats: 0, last: 0, first: null }));
    d.last = Math.max(d.last, dep);
    const until = Math.max(E + X + 30, useDep.get(key) || 0);
    if (dep >= E && dep <= until) { d.win++; d.seats += CAP[Z.Y.tType[ti]] || 60; d.stops.add(D.net.stops[s][0]); if (d.first == null) d.first = dep; }
  }
  const rows = [];
  for (const [key, v] of dem) {
    const d = dirs.get(key) || { key, head: key, mode: "バス", stops: new Set(), win: 0, seats: 0, last: 0, first: null };
    const people = (NT * v) / W, lack = Math.max(0, people - d.seats);
    rows.push({ head: d.head, mode: d.mode, stops: [...d.stops].slice(0, 3), trips: d.win, seats: d.seats, people, lack, buses: Math.ceil(lack / 60), last: d.last, first: d.first });
  }
  rows.sort((a, b) => b.people - a.people);
  const lastDep = Z.deps.length ? Z.deps[Z.deps.length - 1][2] : null;
  const extra = rows.reduce((s, r) => s + r.buses, 0);
  return {
    venue: V0, day: DAYS.find((d) => d.bit === bit), end: E, clear: X, attendees: A, share: sh, transit: NT, spread: opt.spread || "all",
    ng: now.ng, rail: now.rail, ngPeople: NT * now.ng, railPeople: NT * now.rail, walkers: (NT * walkers) / W,
    curve, safe5, safe10, munis: munis.slice(0, 8), dirs: rows.slice(0, 10), extra, lastDep,
    basePop: W, basePopRaw: w.raw, venueStops: Z.src.length, srcNames: [...new Set(Z.src.map(([s]) => D.net.stops[s][0]))].slice(0, 6),
  };
}
function missFrac(LD, E, X) {
  if (LD >= E + X) return 0;
  if (LD < E) return 1;
  return (E + X - LD) / X;
}
function latestUnder(curve, th) {
  let best = null;
  for (const [e, ng] of curve) if (ng <= th) best = e; else if (best != null) break;
  return best;
}
function weights(D, Z, spread) {
  const key = spread || "all";
  Z.w = Z.w || {};
  if (Z.w[key]) return Z.w[key];
  const M = D.mesh.rows, w = new Float64Array(M.length);
  let total = 0, raw = 0;
  for (let i = 0; i < M.length; i++) {
    if (!Z.base[i]) continue;
    const decay = key === "near" ? Math.exp(-Z.dv[i] / 10000) : 1;
    w[i] = M[i][2] * decay; total += w[i]; raw += M[i][2];
  }
  return (Z.w[key] = { w, total, raw });
}
function dirKey(D, Y, ti) {
  return (MODE[Y.tType[ti]] || "バス") + "｜" + D.net.heads[Y.tHead[ti]];
}

// ---- 地図用：メッシュごとの状態 ----
// 0 帰れる, 1 一部帰れない, 2 帰れない, 3 鉄道なら帰れるかも, 4 歩いて帰れる, -1 数えていない
export function meshStates(D, opt) {
  const V0 = D.venues.find((v) => v.id === opt.venue) || D.venues[0];
  const bit = opt.day || 1, E = opt.end ?? 1260, X = Math.max(1, opt.clear ?? V0.clear ?? 30);
  const Z = venueDay(D, V0.id, bit), M = D.mesh.rows, out = new Int8Array(M.length);
  for (let i = 0; i < M.length; i++) {
    if (!Z.base[i]) { out[i] = -1; continue; }
    if (Z.base[i] === 2) { out[i] = 4; continue; }
    const f = missFrac(Z.LDm[i], E, X);
    out[i] = f === 0 ? 0 : M[i][4] ? 3 : f < 1 ? 1 : 2;
  }
  return out;
}

// ---- 文章 ----
// 18:00〜終演+90分で、15分あたりの増え方がいちばん大きいところ（8ポイント以上）
export function cliff(R) {
  let best = null;
  for (let i = 3; i < R.curve.length; i++) {
    const [e, ng] = R.curve[i], [e0, ng0] = R.curve[i - 3];
    if (e < 1080 || e > R.end + 90) continue;
    const j = ng - ng0;
    if (j >= 0.08 && (!best || j > best.jump)) best = { from: e0, to: e, jump: j };
  }
  return best;
}
export function lead(R) {
  const V = R.venue.name, ppl = r10(R.ngPeople);
  let s = `${V}で${R.day.label}に${hm(R.end)}終演だと、公共交通で帰る約${r10(R.transit).toLocaleString()}人のうち、約${ppl.toLocaleString()}人（${pc(R.ng)}）が家の近くまで帰れない見込みです。`;
  const cl = cliff(R);
  if (cl) s += `いちばん急に増えるのは${hm(cl.from)}〜${hm(cl.to)}の終演で、15分で${Math.round(cl.jump * 100)}ポイント増えます。`;
  if (R.ng > 0.05 && R.safe5 != null) s += `${hm(R.safe5)}までに終えれば5%以下になります。`;
  else if (R.ng > 0.05) s += `この日のダイヤでは、16時に終えても5%以下になりません。`;
  if (R.extra > 0) s += `会場の乗り場を出る便では席が足りず、臨時バスが約${R.extra}台要ります。`;
  return s;
}
export function findVenue(D, q) {
  if (!q) return D.venues[0];
  const s = String(q).replace(/\s/g, "");
  return D.venues.find((v) => v.id === s) || D.venues.find((v) => v.name.includes(s) || s.includes(v.name)) || D.venues.find((v) => [...s].filter((c) => v.name.includes(c)).length >= Math.min(4, s.length));
}
