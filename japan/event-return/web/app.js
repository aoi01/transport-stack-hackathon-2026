// 終演時刻アラート：画面（web/index.html と mcp-app の両方で使う）
import * as C from "./core.js";

const $ = (id) => document.getElementById(id);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
const num = (x) => C.r10(x).toLocaleString("ja-JP");
const VIEWS = ["kekka", "chizu", "about"];

export const DEFAULTS = { view: "kekka", venue: "egao", day: 2, end: 1260, attendees: 5000, share: 0.3, clear: null, spread: "all", zoom: "city" };

export function mount(D, { onChange, nav = "hash" } = {}) {
  C.prep(D);
  const st = { ...DEFAULTS };
  // 会場
  const fillVenues = () => ($("vs").innerHTML = D.venues.map((v) => `<option value="${esc(v.id)}">${esc(v.name)}${v.area ? `（${esc(v.area)}）` : ""}</option>`).join(""));
  fillVenues();
  // ボタン類
  for (const b of document.querySelectorAll("#days button")) b.onclick = () => set({ day: +b.dataset.v });
  for (const b of document.querySelectorAll("#spread button")) b.onclick = () => set({ spread: b.dataset.v });
  for (const b of document.querySelectorAll("#zoom button")) b.onclick = () => set({ zoom: b.dataset.v });
  $("vs").onchange = () => set({ venue: $("vs").value, clear: null });
  $("end").oninput = () => set({ end: +$("end").value });
  $("att").onchange = () => set({ attendees: Math.max(10, +$("att").value || 0) });
  $("share").oninput = () => set({ share: +$("share").value / 100 });
  $("clr").oninput = () => set({ clear: +$("clr").value });
  for (const a of document.querySelectorAll("nav a[data-v]")) a.onclick = (e) => { if (nav !== "hash") e.preventDefault(); set({ view: a.dataset.v }); };
  if (nav === "hash") {
    const fromHash = () => { const v = location.hash.slice(1); if (VIEWS.includes(v)) set({ view: v }, true); };
    window.addEventListener("hashchange", fromHash);
    fromHash();
  }
  $("map").addEventListener("mousemove", (e) => hover(D, st, e));
  $("map").addEventListener("mouseleave", () => ($("maph").textContent = "地図の上にカーソルを置くと、その場所の人口と、帰れる最終の退場時刻が出ます。"));
  renderAbout(D);
  // 幅が変わったらグラフと地図を描き直す
  let lw = { curve: 0, map: 0 };
  const ro = new ResizeObserver(() => {
    const wc = $("curve").clientWidth, wm = $("map").clientWidth;
    if (st.view === "kekka" && lastR && wc && Math.abs(wc - lw.curve) > 4) { lw.curve = wc; chart(lastR); }
    if (st.view === "chizu" && wm && Math.abs(wm - lw.map) > 4) { lw.map = wm; render(D, st); }
  });
  ro.observe($("curve")); ro.observe($("map"));
  function set(patch, quiet) {
    Object.assign(st, patch);
    render(D, st);
    if (!quiet && onChange) onChange({ ...st });
  }
  set({}, true);
  // 一覧にない会場（MCPのツールで地点を指定されたとき）を足す
  const addVenue = (v) => { if (!D.venues.some((x) => x.id === v.id)) { D.venues.push(v); fillVenues(); } };
  return { set, get: () => ({ ...st }), addVenue };
}

export function render(D, st) {
  const V = D.venues.find((v) => v.id === st.venue) || D.venues[0];
  const clear = st.clear ?? V.clear;
  const R = C.evaluate(D, { venue: V.id, day: st.day, end: st.end, clear, attendees: st.attendees, share: st.share, spread: st.spread });
  // 表示の切り替え
  for (const v of VIEWS) { $("v-" + v).classList.toggle("on", st.view === v); }
  for (const a of document.querySelectorAll("nav a[data-v]")) {
    if (a.dataset.v === st.view) a.setAttribute("aria-current", "page");
    else a.removeAttribute("aria-current");
  }
  $("common").hidden = st.view === "about";
  // コントロール
  $("vs").value = V.id;
  for (const b of document.querySelectorAll("#days button")) b.setAttribute("aria-pressed", +b.dataset.v === st.day);
  for (const b of document.querySelectorAll("#spread button")) b.setAttribute("aria-pressed", b.dataset.v === st.spread);
  for (const b of document.querySelectorAll("#zoom button")) b.setAttribute("aria-pressed", b.dataset.v === st.zoom);
  $("end").value = st.end; $("endv").textContent = C.hm(st.end);
  $("att").value = st.attendees;
  $("share").value = Math.round(st.share * 100); $("sharev").textContent = Math.round(st.share * 100);
  $("clr").value = clear; $("clrv").textContent = clear;
  $("dayn").textContent = R.day.date + "で計算します。";
  if (st.view === "kekka") renderMain(D, R);
  if (st.view === "chizu") renderMap(D, st, R);
  return R;
}

function renderMain(D, R) {
  $("lead").innerHTML = leadHtml(R);
  const s = (e) => R.curve.find((c) => c[0] === e);
  const e30 = s(R.end - 30), e60 = s(R.end - 60);
  $("cards").innerHTML = `
  <div class="card b"><h3>帰れない人</h3><div class="big">${num(R.ngPeople)}人</div><div class="mut">公共交通で帰る${num(R.transit)}人の${C.pc(R.ng)}。${e30 ? `30分早めると${C.pc(e30[1])}、1時間早めると${e60 ? C.pc(e60[1]) : "—"}。` : ""}</div></div>
  <div class="card b"><h3>臨時バス</h3><div class="big">${R.extra ? `約${R.extra}台` : "要らない"}</div><div class="mut">終演から${R.clear + 30}分のあいだに会場の乗り場を出る便で運べる人数と比べた（1台60人）。</div></div>
  <div class="card"><h3>帰れない人を5%以下にできる終演</h3><div class="big">${R.safe5 != null ? C.hm(R.safe5) + "まで" : "なし"}</div><div class="mut">10%以下なら${R.safe10 != null ? C.hm(R.safe10) + "まで" : "—"}。会場の乗り場の最終便は${C.hm(R.lastDep)}。</div></div>
  <div class="card"><h3>鉄道なら帰れるかもしれない人</h3><div class="big">${num(R.railPeople)}人</div><div class="mut">バス・市電・電鉄では帰れないが、JRなどの駅から1km以内に住む人。JRなどの時刻表はオープンデータにないので「帰れない」に入れていない。</div></div>`;
  chart(R);
  // 方面
  $("dirh").textContent = `会場の乗り場を出る便と、乗りたい人（終演から${R.clear + 30}分のあいだ）`;
  $("dirs").querySelector("tbody").innerHTML = R.dirs.map((d) => `<tr><td>${esc(d.head)}行き<span class="tag g">${esc(d.mode)}</span></td><td>${esc(d.stops.join("、") || "—")}</td><td class="n">${d.trips}便</td><td class="n">${num(d.seats)}人</td><td class="n">${num(d.people)}人</td><td class="n">${d.lack ? `<b class="red">${num(d.lack)}人</b>` : "0"}</td><td class="n">${d.buses ? `<b>${d.buses}台</b>` : "—"}</td><td class="n">${C.hm(d.last)}</td></tr>`).join("") || `<tr><td colspan="8">帰れる人がいません。</td></tr>`;
  $("dirn").textContent = `会場から${C.VENUE_R}m以内の乗り場（${R.venueStops}か所：${R.srcNames.join("、")}など）。乗りたい人は、退場の${R.clear}分を${C.SLICES}つに分け、それぞれの時刻に会場を出た人が、いちばん早く家の近くに着く行き方で最初に乗る便の行き先で分けた。歩いて帰れる人（会場から2km以内）は約${num(R.walkers)}人。`;
  $("munis").querySelector("tbody").innerHTML = R.munis.map((m) => `<tr><td>${esc(m.name)}</td><td class="n">${num(m.people)}人</td><td><div class="bar"><i class="r" style="width:${Math.max(2, (m.people / (R.munis[0]?.people || 1)) * 100) * 1.6}px"></i></div></td></tr>`).join("") || `<tr><td colspan="3">帰れない人はいません。</td></tr>`;
}

function leadHtml(R) {
  const V = esc(R.venue.name);
  let s = `${V}で${R.day.label}に<em>${C.hm(R.end)}終演</em>だと、公共交通で帰る約${num(R.transit)}人のうち、<em>約${num(R.ngPeople)}人（${C.pc(R.ng)}）</em>が家の近くまで帰れません。`;
  const cl = C.cliff(R);
  if (cl) s += `帰れない人がいちばん急に増えるのは${C.hm(cl.from)}〜${C.hm(cl.to)}の終演で、15分で${Math.round(cl.jump * 100)}ポイント増えます。`;
  if (R.extra > 0) s += `会場の乗り場を出る便では席が足りず、臨時バスが約${R.extra}台要ります。`;
  return s;
}

let lastR = null;
function chart(R) {
  lastR = R;
  const box = $("curve"), W = Math.max(300, Math.round(box.clientWidth || 960)), narrow = W < 600;
  const H = narrow ? 220 : 280, L = 48, Rr = 12, T = 16, B = 30;
  const x0 = 960, x1 = 1410, xs = (e) => L + ((e - x0) / (x1 - x0)) * (W - L - Rr), ys = (p) => T + (1 - p) * (H - T - B);
  const ng = R.curve.map(([e, a]) => `${xs(e).toFixed(1)},${ys(a).toFixed(1)}`);
  const rl = R.curve.map(([e, a, b]) => `${xs(e).toFixed(1)},${ys(Math.min(1, a + b)).toFixed(1)}`);
  const area = (pts) => `M${xs(x0)},${ys(0)} L${pts.join(" L")} L${xs(x1)},${ys(0)} Z`;
  const band = `M${rl.join(" L")} L${[...ng].reverse().join(" L")} Z`;
  let g = "";
  for (let p = 0; p <= 1; p += 0.25) g += `<line class="c-ax" x1="${L}" x2="${W - Rr}" y1="${ys(p)}" y2="${ys(p)}"/><text class="c-m" x="${L - 6}" y="${ys(p) + 4}" text-anchor="end">${p * 100}%</text>`;
  for (let e = 960; e <= 1410; e += narrow ? 120 : 60) g += `<text class="c-m" x="${xs(e)}" y="${H - 9}" text-anchor="middle">${C.hm(e)}</text>`;
  const cur = R.curve.find((c) => c[0] === R.end) || [R.end, R.ng, R.rail];
  const lx = xs(R.end) + 8 > W - 130 ? xs(R.end) - 8 : xs(R.end) + 8, anc = lx < xs(R.end) ? "end" : "start";
  const mk = `<line class="c-tick top" x1="${xs(R.end)}" x2="${xs(R.end)}" y1="${T}" y2="${H - B}"/><circle cx="${xs(R.end)}" cy="${ys(cur[1])}" r="5" fill="var(--red)"/><text class="c-p top" x="${lx}" y="${Math.max(ys(cur[1]) - 10, T + 14)}" text-anchor="${anc}">${C.hm(R.end)}終演 ${C.pc(cur[1])}</text>`;
  const s5 = R.safe5 != null ? `<line class="c-tick" x1="${xs(R.safe5)}" x2="${xs(R.safe5)}" y1="${ys(0.05) - 8}" y2="${ys(0)}" stroke-dasharray="3 3"/>` : "";
  box.innerHTML = `<svg width="${W}" height="${H}" viewBox="0 0 ${W} ${H}" role="img" aria-label="終演時刻ごとの帰れない人の割合">${g}<path d="${band}" fill="var(--mut)" fill-opacity=".25"/><path d="${area(ng)}" class="c-area r"/>${s5}${mk}</svg>`;
}

// ---- 地図 ----
const PLACES = [["熊本駅", 32.7898, 130.6887], ["桜町", 32.7997, 130.7023], ["光の森", 32.8696, 130.7836], ["健軍", 32.7893, 130.7564], ["八代", 32.507, 130.601], ["宇土", 32.687, 130.659], ["本渡", 32.458, 130.193], ["玉名", 32.935, 130.563], ["山鹿", 33.017, 130.691], ["菊池", 32.979, 130.813], ["大津", 32.879, 130.868], ["阿蘇", 32.952, 131.121], ["人吉", 32.21, 130.762], ["水俣", 32.212, 130.408], ["松橋", 32.643, 130.668], ["荒尾", 32.987, 130.433], ["益城", 32.791, 130.815], ["御船", 32.715, 130.803], ["植木", 32.904, 130.69]];
const COL = { 0: "#2f6fbf", 1: "#e08a1e", 2: "#c8231a", 3: "#8a8f96", 4: "#0a3f7a" };
function box(D, st) {
  const V = D.venues.find((v) => v.id === st.venue) || D.venues[0];
  if (st.zoom === "pref") return { la0: 32.08, la1: 33.22, lo0: 129.95, lo1: 131.3 };
  const cla = 32.81, clo = 130.73;
  return { la0: cla - 0.17, la1: cla + 0.17, lo0: clo - 0.2, lo1: clo + 0.2, V };
}
function renderMap(D, st, R) {
  const cv = $("map"), dpr = window.devicePixelRatio || 1, w = cv.clientWidth || 800, h = Math.round(w * 0.78);
  cv.width = w * dpr; cv.height = h * dpr; cv.style.height = h + "px";
  const ctx = cv.getContext("2d"); ctx.setTransform(dpr, 0, 0, dpr, 0, 0); ctx.clearRect(0, 0, w, h);
  const b = box(D, st), k = Math.cos((32.8 * Math.PI) / 180);
  const sx = Math.min(w / ((b.lo1 - b.lo0) * k), h / (b.la1 - b.la0));
  const ox = (w - (b.lo1 - b.lo0) * k * sx) / 2, oy = (h - (b.la1 - b.la0) * sx) / 2;
  const px = (la, lo) => [ox + (lo - b.lo0) * k * sx, oy + (b.la1 - la) * sx];
  const cell = Math.max(1.5, (15 / 3600) * sx * 0.96), cw = Math.max(1.5, (22.5 / 3600) * k * sx * 0.96);
  const S = C.meshStates(D, { venue: st.venue, day: st.day, end: st.end, clear: st.clear ?? R.clear });
  const M = D.mesh.rows;
  const th = document.documentElement.dataset.theme;
  const dark = th ? th === "dark" : matchMedia("(prefers-color-scheme: dark)").matches;
  for (let i = 0; i < M.length; i++) {
    const [la, lo] = M[i];
    if (la < b.la0 || la > b.la1 || lo < b.lo0 || lo > b.lo1) continue;
    const s = S[i];
    ctx.fillStyle = s < 0 ? (dark ? "#2a3038" : "#e3e7ec") : COL[s];
    const [x, y] = px(la, lo);
    ctx.fillRect(x - cw / 2, y - cell / 2, cw, cell);
  }
  ctx.font = "bold 12px BIZ UDPGothic, sans-serif"; ctx.textAlign = "center";
  for (const [n, la, lo] of PLACES) {
    if (la < b.la0 || la > b.la1 || lo < b.lo0 || lo > b.lo1) continue;
    const [x, y] = px(la, lo);
    ctx.lineWidth = 3; ctx.strokeStyle = dark ? "#0f1216" : "#fff"; ctx.strokeText(n, x, y - 6); ctx.fillStyle = dark ? "#eef1f4" : "#141414"; ctx.fillText(n, x, y - 6);
  }
  const V = R.venue, [vx, vy] = px(V.lat, V.lon);
  ctx.fillStyle = "#141414"; ctx.beginPath(); ctx.arc(vx, vy, 7, 0, Math.PI * 2); ctx.fill(); ctx.strokeStyle = "#fff"; ctx.lineWidth = 2; ctx.stroke();
  ctx.lineWidth = 4; ctx.strokeStyle = dark ? "#0f1216" : "#fff"; ctx.strokeText(V.name, vx, vy + 22); ctx.fillStyle = dark ? "#fff" : "#000"; ctx.fillText(V.name, vx, vy + 22);
  cv._px = { b, k, sx, ox, oy };
  $("maplead").innerHTML = `${esc(V.name)}を${C.hm(R.end)}に終えたとき（退場${R.clear}分）。<span style="color:${COL[2]}">■</span>は帰れない、<span style="color:${COL[1]}">■</span>は早く出た人だけ帰れる、<span style="color:${COL[0]}">■</span>は帰れる、<span style="color:${COL[4]}">■</span>は歩いて帰れる、<span style="color:${COL[3]}">■</span>はJRなどの鉄道なら帰れるかもしれない。薄い灰色は、16時に出ても公共交通で帰れない場所か、停留所から1km以上離れた場所（数えていない）。`;
}
function hover(D, st, e) {
  const cv = $("map"), p = cv._px; if (!p) return;
  const r = cv.getBoundingClientRect(), x = e.clientX - r.left, y = e.clientY - r.top;
  const lo = p.b.lo0 + (x - p.ox) / (p.k * p.sx), la = p.b.la1 - (y - p.oy) / p.sx;
  const M = D.mesh.rows; let bi = -1, bd = 1e9;
  for (let i = 0; i < M.length; i++) { const d = Math.abs(M[i][0] - la) + Math.abs(M[i][1] - lo) * 0.84; if (d < bd) { bd = d; bi = i; } }
  if (bi < 0 || bd > 0.01) { $("maph").textContent = "（人の住んでいない場所）"; return; }
  const V = D.venues.find((v) => v.id === st.venue) || D.venues[0];
  const Z = C.venueDay(D, V.id, st.day), m = M[bi], ld = Z.LDm[bi];
  const t = Z.base[bi] === 2 ? "会場から2km以内なので歩いて帰れる" : !Z.base[bi] ? "16時に出ても公共交通では帰れない（数えていない）" : `会場を${C.hm(ld)}までに出れば帰れる`;
  $("maph").textContent = `${D.mesh.munis[m[3]]}・人口${m[2].toLocaleString()}人：${t}${m[4] ? "（JRなどの駅から1km以内）" : ""}`;
}

function renderAbout(D) {
  const m = D.meta;
  $("feeds").innerHTML = m.feeds.map((f) => `<li>${esc(f.org)}「${esc(f.name)}」（${esc(f.license)}）</li>`).join("");
  $("poptot").textContent = Math.round(m.pop_total / 1000).toLocaleString();
  $("poprail").textContent = Math.round(m.pop_other_rail / 1000).toLocaleString();
}
