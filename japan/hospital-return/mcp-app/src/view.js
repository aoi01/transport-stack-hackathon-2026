// View for 通院の帰り便ナビ (MCP Apps). Uses the App class from @modelcontextprotocol/ext-apps
// (https://apps.extensions.modelcontextprotocol.io/api/modules/app.html) to receive tool results from the host,
// tell the model what the user is looking at, and open links.
import { App } from "@modelcontextprotocol/ext-apps";
import dataB64 from "./data.b64?raw";
import {
  TY, FAST_TAIL, SLOTS, hm, pc, clean, htype, dist, walkMap, pname, sname, label,
  dests, lb, inHosp, evalSlot, slotTable, destList, defDest, afterVisit, nearPharmacies,
  groups, avgW, ranking, shifts,
} from "../core.js";

const $ = (s) => document.querySelector(s);
const esc = (s) => String(s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
const VIEWS = ["yoyaku", "kyou", "jigyosha", "about"];
let D = null;
const st = { view: "yoyaku", h: null, pl: null, ty: null, mode: "full", tf: 30, slot: null, ft: 690, win: "660-840", jh: null, all: false };
let pending = null; // selection from a tool result that arrived before the data was ready

const app = new App({ name: "通院の帰り便ナビ", version: "1.0.0" });

async function loadData() {
  const bin = Uint8Array.from(atob(dataB64.trim()), (c) => c.charCodeAt(0));
  const stream = new Blob([bin]).stream().pipeThrough(new DecompressionStream("gzip"));
  return JSON.parse(await new Response(stream).text());
}

function fillHosp() {
  const hs = D.hospitals.map((h, i) => [h, i]).filter(([h]) => h.t.length).sort((a, b) => a[0].s.localeCompare(b[0].s, "ja"));
  $("#hs").innerHTML = hs.map(([h, i]) => '<option value="' + i + '">' + esc(clean(h.s)) + "</option>").join("");
  $("#ty").innerHTML = Object.entries(TY).map(([k, v]) => '<option value="' + k + '">' + esc(v.n) + "</option>").join("");
}
function fillDest(keep) {
  const h = D.hospitals[st.h];
  const L = destList(D, h).sort((a, b) => b.n - a.n || a.ride - b.ride);
  const q = $("#dq").value.trim();
  const shown = q ? L.filter((x) => pname(D, x.pl).includes(q)) : L;
  if (!keep || !dests(D, h).has(st.pl)) st.pl = defDest(D, h);
  const opts = shown.slice(0, 400);
  if (!opts.some((x) => x.pl === st.pl)) { const cur = L.find((x) => x.pl === st.pl); if (cur) opts.unshift(cur); }
  $("#ds").innerHTML = opts.map((x) => '<option value="' + x.pl + '">' + esc(pname(D, x.pl)) + "（1日" + x.n + "便・約" + Math.round(x.ride) + "分）</option>").join("");
  $("#ds").value = String(st.pl);
}
function setHosp(i, pl) {
  st.h = i;
  const h = D.hospitals[i];
  st.ty = htype(h);
  $("#hs").value = String(i);
  $("#ty").value = st.ty;
  $("#tyn").textContent = "病床 " + h.b + "。近くの乗り場：" + h.near.slice(0, 3).map(([s, d]) => sname(D, s) + " " + d + " m").join("、");
  $("#dq").value = "";
  st.pl = pl != null && dests(D, h).has(pl) ? pl : null;
  fillDest(st.pl != null);
  st.slot = null;
  st.jh = i;
}
function applySelection(sc) {
  if (!sc || !D) { pending = sc; return; }
  if (sc.h != null && D.hospitals[sc.h] && D.hospitals[sc.h].t.length) setHosp(sc.h, sc.pl);
  if (sc.ty && TY[sc.ty]) { st.ty = sc.ty; $("#ty").value = sc.ty; }
  if (sc.mode === "fast" || sc.mode === "full") st.mode = sc.mode;
  if (sc.tf) { st.tf = sc.tf; $("#tf").value = sc.tf; }
  if (sc.slot != null && SLOTS.includes(sc.slot)) st.slot = sc.slot;
  if (sc.ft != null) { st.ft = sc.ft; $("#ft").value = hm(sc.ft).padStart(5, "0"); }
  if (VIEWS.includes(sc.view)) st.view = sc.view;
  render();
}

let ctxTimer = null;
function tellModel(text) {
  clearTimeout(ctxTimer);
  ctxTimer = setTimeout(() => { app.updateModelContext({ content: [{ type: "text", text }] }).catch(() => {}); }, 600);
}

function render() {
  for (const x of VIEWS) document.getElementById("v-" + x).classList.toggle("on", x === st.view);
  for (const a of document.querySelectorAll("#tabs a")) {
    if (a.dataset.v === st.view) a.setAttribute("aria-current", "page");
    else a.removeAttribute("aria-current");
  }
  if (!D) return;
  $("#common").hidden = !(st.view === "yoyaku" || st.view === "kyou");
  for (const b of document.querySelectorAll("#seg button")) b.setAttribute("aria-pressed", String(b.dataset.v === st.mode));
  $("#tfv").textContent = st.tf;
  if (st.view === "yoyaku") rYoyaku();
  else if (st.view === "kyou") rKyou();
  else if (st.view === "jigyosha") rJig();
}

let chartState = null;
function rYoyaku() {
  const h = D.hospitals[st.h], T = st.mode === "fast" ? FAST_TAIL : st.tf;
  const { a, R, best, worst } = slotTable(D, h, st.pl, st.ty, T);
  const pmf = inHosp(st.ty);
  if (st.slot == null || !SLOTS.includes(st.slot)) st.slot = best ? best.S : 600;
  const dn = pname(D, st.pl), last = a[a.length - 1];
  $("#l1").innerHTML = best
    ? esc(clean(h.s)) + "から" + esc(dn) + "まで、平日は" + a.length + "便（最終 " + hm(last.dep) + "発）。<em>" + hm(best.S) + "の予約</em>なら15分以内に乗れる見込みが" + pc(best.r.p15) + (worst && worst.S !== best.S ? "、" + hm(worst.S) + "だと" + pc(worst.r.p15) + "。" : "。")
    : esc(dn) + "へ帰れる便がこの時間帯にありません。";
  const T2 = st.mode === "fast" ? st.tf : FAST_TAIL;
  const alt = slotTable(D, h, st.pl, st.ty, T2).best;
  $("#l1b").textContent = alt
    ? st.mode === "fast"
      ? "会計と薬を病院で済ませる（" + st.tf + "分）なら、おすすめは" + hm(alt.S) + "の予約で" + pc(alt.r.p15) + "。"
      : "後払いにして薬を帰り道で受け取るなら、おすすめは" + hm(alt.S) + "の予約で" + pc(alt.r.p15) + "（病院を出るのが早まるので、合う便が変わります）。"
    : "";
  const cur = R.find((x) => x.S === st.slot).r;
  $("#slots tbody").innerHTML = R.map(({ S, r }) => {
    const top = [...r.by.entries()].sort((x, y) => y[1] - x[1]).slice(0, 2).map(([b, p]) => hm(b.dep) + "発（" + hm(b.arr) + "着）" + pc(p)).join("、") || "—";
    const late = h.r1 && h.pm === 0 && S > h.r1 ? '<span class="tag g">午前受付は' + hm(h.r1) + "まで</span>" : "";
    return '<tr tabindex="0" data-s="' + S + '" aria-selected="' + (S === st.slot) + '"><td><b>' + hm(S) + "</b>" + (best && S === best.S ? '<span class="tag">おすすめ</span>' : "") + late + "</td><td>" + esc(top) + (r.none > 0.05 ? '<br><span class="mut">帰りの便がない ' + pc(r.none) + "</span>" : "") + '</td><td class="n">' + (isNaN(r.ew) ? "—" : Math.round(r.ew) + "分") + '</td><td><div class="bar"><i class="' + (best && S === best.S ? "r" : "") + '" style="width:' + Math.round(r.p15 * 120) + 'px"></i>' + pc(r.p15) + '</div></td><td class="n">' + (r.q80 ? hm(r.q80) : "—") + "</td></tr>";
  }).join("");
  $("#slotn").textContent = "待ち時間は" + TY[st.ty].n + "の全国の分布。診察後に病院を出るまで" + T + "分、乗り場まで歩く時間を含めて計算。";
  const cnt = new Map();
  for (const x of a) cnt.set(x.w, (cnt.get(x.w) || 0) + 1);
  const wMain = [...cnt.entries()].sort((x, y) => y[1] - x[1])[0][0];
  chartState = { S: st.slot, T, a, pmf, r: cur, wMain };
  $("#chartcap").textContent = hm(st.slot) + "の予約の場合（表の行を押すと切り替わります）";
  drawChart();
  tellModel("ユーザーは通院の帰り便ナビで「予約の時間を選ぶ」を見ている。病院：" + clean(h.s) + "、降りる停留所：" + dn + "、病院を出るまで" + T + "分。" + (best ? "おすすめ " + hm(best.S) + "（15分以内に乗れる見込み " + pc(best.r.p15) + "）。" : "") + "選んでいる予約 " + hm(st.slot) + "：15分以内 " + pc(cur.p15) + "、平均の待ち " + (isNaN(cur.ew) ? "—" : Math.round(cur.ew) + "分") + "。");
}

function drawChart() {
  const box = $("#chart");
  if (!chartState || !box.clientWidth) return;
  const { S, T, a, pmf, r, wMain } = chartState;
  const W = box.clientWidth, H = 280, x0 = S - 10, x1 = S + 320;
  const X = (t) => 12 + ((t - x0) / (x1 - x0)) * (W - 24);
  const base = H - 46, top = 78;
  const bins = new Map();
  for (let k = 0; k < pmf.length; k++) {
    const p = pmf[k];
    if (!p) continue;
    const b = Math.floor((S + k + T + wMain) / 5) * 5;
    bins.set(b, (bins.get(b) || 0) + p);
  }
  const ks = [...bins.keys()].sort((x, y) => x - y).filter((b) => b < x1);
  const mx = Math.max(...ks.map((b) => bins.get(b)));
  const Y = (p) => base - (p / mx) * (base - top);
  let d = "M" + X(ks[0]).toFixed(1) + "," + base;
  for (const b of ks) { const y = Y(bins.get(b)).toFixed(1); d += "L" + X(b).toFixed(1) + "," + y + "L" + Math.min(X(b + 5), W - 12).toFixed(1) + "," + y; }
  d += "L" + Math.min(X(ks[ks.length - 1] + 5), W - 12).toFixed(1) + "," + base + "Z";
  let s = '<svg viewBox="0 0 ' + W + " " + H + '" role="img" aria-label="停留所に着く時刻の分布とバスの発車時刻">';
  for (let t = Math.ceil(x0 / 60) * 60; t <= x1; t += 60) s += '<line class="c-ax" x1="' + X(t) + '" x2="' + X(t) + '" y1="22" y2="' + base + '"/><text class="c-m" x="' + (X(t) + 4) + '" y="16">' + t / 60 + "時</text>";
  s += '<path class="c-area" d="' + d + '"/>';
  const peak = ks.reduce((m, b) => (bins.get(b) > bins.get(m) ? b : m), ks[0]);
  s += '<text class="c-lab" x="' + Math.min(X(peak) + 8, W - 150) + '" y="' + (Y(bins.get(peak)) + 18) + '">停留所に着く頃</text>';
  const topB = [...r.by.entries()].sort((x, y) => y[1] - x[1])[0];
  let lastX = -99, row = 0;
  const seen = new Set();
  for (const t of a.filter((t) => t.dep >= x0 && t.dep <= x1)) {
    if (seen.has(t.dep)) continue;
    seen.add(t.dep);
    const p = [...r.by.entries()].filter(([b]) => b.dep === t.dep).reduce((s2, [, v]) => s2 + v, 0);
    const isTop = topB && topB[0].dep === t.dep, x = X(t.dep);
    row = x - lastX < 40 ? 1 - row : 0;
    lastX = x;
    const xl = Math.max(22, Math.min(W - 22, x));
    s += '<line class="c-tick' + (isTop ? " top" : "") + '" x1="' + x + '" x2="' + x + '" y1="' + (top - 22) + '" y2="' + base + '"/>';
    s += '<text class="c-t" text-anchor="middle" x="' + xl + '" y="' + (base + 16 + row * 14) + '">' + hm(t.dep) + "</text>";
    if (p >= 0.02) s += '<text class="c-p' + (isTop ? " top" : "") + '" text-anchor="middle" x="' + xl + '" y="' + (top - 28 - row * 16) + '">' + pc(p) + "</text>";
  }
  box.innerHTML = s + "</svg>";
}
const chartObserver = new ResizeObserver(drawChart);
chartObserver.observe($("#chart"));

function tripLi(t, best) {
  const l = label(D, t.li);
  return "<li" + (t === best ? ' style="font-weight:700"' : "") + ">" + hm(t.dep) + "発（" + esc(sname(D, t.bs)) + "）→ " + hm(t.arr) + '着　<span class="mut">' + esc(l.org) + " " + esc(l.route) + (l.hs ? " " + esc(l.hs) + "行き" : "") + "</span></li>";
}
function rKyou() {
  const h = D.hospitals[st.h], dn = pname(D, st.pl);
  const sc = afterVisit(D, h, st.pl, st.ft, st.tf);
  const [A, B] = sc;
  $("#l2").innerHTML = A.best && B.best
    ? A.best.arr - B.best.arr > 0 ? "帰り道で受け取ると、" + esc(dn) + "に<em>" + (A.best.arr - B.best.arr) + "分早く</em>着きます（" + hm(B.best.arr) + "着）。" : "この時刻だと、どちらでも同じ便になります（" + hm(B.best.arr) + "着）。"
    : B.best ? "病院で済ませると今日の便がなくなります。帰り道で受け取れば " + hm(B.best.arr) + "着。" : "この時刻のあと、" + esc(dn) + "へ直通の便がありません。";
  $("#cards").innerHTML = sc.map((x) => '<div class="card ' + x.k + '"><h3>' + esc(x.n) + "（" + x.t + '分）</h3><div class="mut">病院を出る ' + hm(x.L) + "</div>" + (x.best ? '<div class="big">' + hm(x.best.arr) + "着</div><ol>" + x.list.map((t) => tripLi(t, x.best)).join("") + "</ol>" : '<div class="big">便なし</div>') + "</div>").join("");
  const arr = B.best ? B.best.arr : null;
  const ph = nearPharmacies(D, st.pl, arr);
  $("#ph3").textContent = dn + "の近くの薬局（600 m 以内）";
  $("#phn").textContent = arr ? "帰り道で受け取る場合、停留所に" + hm(arr) + "に着いてから歩いた時刻で、開いているかを見ています。" : "";
  $("#ph tbody").innerHTML = ph.length
    ? ph.map((p) => "<tr><td>" + esc(p.name) + '<br><span class="mut">' + esc(p.addr) + '</span></td><td class="n">' + p.d + " m</td><td>" + (p.wk.length ? p.wk.map(([s, e]) => hm(s) + "〜" + hm(e)).join("、") : "水曜の営業時間の登録なし") + "</td><td>" + (p.at == null ? "—" : p.open ? "<b>開いている（" + hm(p.at) + "）</b>" : '<span class="mut">閉まっている</span>') + "</td></tr>").join("")
    : '<tr><td colspan="4">600 m 以内に薬局がありません。</td></tr>';
  tellModel("ユーザーは通院の帰り便ナビで「診察のあと」を見ている。病院：" + clean(h.s) + "、降りる停留所：" + dn + "、診察が終わった時刻 " + hm(st.ft) + "。" + sc.map((x) => x.n + "：" + (x.best ? hm(x.best.dep) + "発→" + hm(x.best.arr) + "着" : "便なし")).join("／") + "。");
}

function tl(a, A, B, mv) {
  const x0 = A - 60, x1 = B + 90;
  const P = (t) => (((t - x0) / (x1 - x0)) * 100).toFixed(2) + "%";
  let s = "";
  for (let t = Math.ceil(x0 / 60) * 60; t <= x1; t += 60) s += '<span style="left:' + P(t) + '">' + t / 60 + "時</span>";
  for (const t of a) {
    if (t.dep < x0 || t.dep > x1) continue;
    if (mv && t === mv.t) s += '<b class="old" style="left:' + P(t.dep) + '"></b><b class="mv" style="left:' + P(t.dep + mv.dd) + '"></b>';
    else s += '<b style="left:' + P(t.dep) + '"></b>';
  }
  return '<div class="tl" aria-hidden="true">' + s + "</div>";
}
function rJig() {
  const [A, B] = st.win.split("-").map(Number);
  const L = ranking(D, A, B);
  const over = L.filter((x) => x.b.w > 30).length, big = L.filter((x) => x.h.b >= 200), bigOver = big.filter((x) => x.b.w > 30).length;
  $("#l3").innerHTML = "病院を出てから乗るまでの平均が<em>30分を超える病院が" + L.length + "か所中" + over + "か所</em>（200床以上では" + big.length + "か所中" + bigOver + "か所）。";
  if (st.jh == null || !L.find((x) => x.i === st.jh)) st.jh = L[0].i;
  const LL = st.all ? L : L.slice(0, 20);
  $("#rkm").hidden = st.all || L.length <= 20;
  $("#rkm").textContent = "残りの" + (L.length - 20) + "か所も表示";
  $("#rk tbody").innerHTML = LL.map(({ h, i, b }) => '<tr tabindex="0" data-h="' + i + '" aria-selected="' + (i === st.jh) + '"><td>' + esc(clean(h.s)) + '</td><td class="n">' + h.b + "</td><td>" + esc(pname(D, b.pl)) + ' 方面</td><td class="n">' + b.n + '</td><td><div class="bar"><i class="' + (b.w > 30 ? "r" : "") + '" style="width:' + Math.min(140, Math.round(b.w * 1.2)) + 'px"></i>' + Math.round(b.w) + '分</div></td><td class="n">' + b.gap + "分</td></tr>").join("");
  const x = L.find((x) => x.i === st.jh), h = x.h, b = x.b, sh = shifts(b, A, B);
  const g = [...groups(D, h).entries()].sort((p, q) => q[1].length - p[1].length).slice(0, 4);
  let s = '<div class="note"><b>' + esc(clean(h.s)) + "</b>：" + esc(pname(D, b.pl)) + " 方面がいちばん便利で、平均 " + Math.round(b.w) + "分待ち。</div>";
  if (sh.length) {
    const m = sh[0], l = label(D, m.t.li);
    s += '<p class="lead">' + hm(m.t.dep) + "発（" + esc(l.org) + " " + esc(l.route) + "）を<em>" + hm(m.t.dep + m.dd) + "発</em>にすると、平均の待ちは" + Math.round(b.w) + "分から" + Math.round(m.w) + "分に。</p>" + tl(b.a, A, B, m) + '<p class="mut">点線が今の発車、赤が動かした発車。ほかの案：' + (sh.slice(1).map((z) => hm(z.t.dep) + "発→" + hm(z.t.dep + z.dd) + "発で" + Math.round(z.w) + "分").join("、") || "なし") + "</p>";
  } else s += '<p class="mut">1本ずらしても平均の待ちはほとんど縮みません。</p>';
  s += "<h3>方面ごとの発車（10時〜15時前後）</h3>" + g.map(([pl, a]) => '<div class="dir"><h4>' + esc(pname(D, pl)) + ' 方面　<span class="mut">1日' + a.length + "便・この時間帯の平均の待ち " + Math.round(avgW(a.map((t) => t.lv), A, B)) + "分</span></h4>" + tl(a, A, B, null) + "</div>").join("");
  $("#jd").innerHTML = s;
  tellModel("ユーザーは通院の帰り便ナビで「バス事業者向け」を見ている。選んでいる病院：" + clean(h.s) + "（" + pname(D, b.pl) + "方面、平均の待ち " + Math.round(b.w) + "分）。" + (sh.length ? "1便ずらし案：" + hm(sh[0].t.dep) + "発を" + hm(sh[0].t.dep + sh[0].dd) + "発に→平均" + Math.round(sh[0].w) + "分。" : ""));
}

// controls
$("#tabs").addEventListener("click", (e) => { const a = e.target.closest("a[data-v]"); if (!a) return; e.preventDefault(); st.view = a.dataset.v; render(); });
$("#hs").addEventListener("change", (e) => { setHosp(+e.target.value); render(); });
$("#ds").addEventListener("change", (e) => { st.pl = +e.target.value; st.slot = null; render(); });
$("#dq").addEventListener("input", () => fillDest(true));
$("#ty").addEventListener("change", (e) => { st.ty = e.target.value; render(); });
$("#seg").addEventListener("click", (e) => { const b = e.target.closest("button"); if (!b) return; st.mode = b.dataset.v; render(); });
$("#tf").addEventListener("input", (e) => { st.tf = +e.target.value; render(); });
$("#ft").addEventListener("change", (e) => { const [h, m] = (e.target.value || "11:30").split(":").map(Number); st.ft = h * 60 + m; render(); });
$("#win").addEventListener("change", (e) => { st.win = e.target.value; render(); });
$("#rkm").addEventListener("click", () => { st.all = true; render(); });
const pick = (sel, fn) => {
  const t = $(sel);
  t.addEventListener("click", (e) => { const r = e.target.closest("tr[data-s],tr[data-h]"); if (r) fn(r); });
  t.addEventListener("keydown", (e) => { if (e.key === "Enter" || e.key === " ") { const r = e.target.closest("tr[data-s],tr[data-h]"); if (r) { e.preventDefault(); fn(r); } } });
};
pick("#slots", (r) => { st.slot = +r.dataset.s; render(); });
pick("#rk", (r) => { st.jh = +r.dataset.h; render(); $("#jd").scrollIntoView({ block: "start" }); });
// links open in the user's browser through the host
document.addEventListener("click", (e) => {
  const a = e.target.closest("a[href^='http']");
  if (!a) return;
  e.preventDefault();
  app.openLink({ url: a.href }).catch(() => {});
});

// host -> view: tool input/result (set before connect so the first result is not missed)
app.ontoolresult = (result) => applySelection(result && result.structuredContent);
app.connect().catch(() => {});

render();
loadData()
  .then((data) => {
    D = data;
    $("#prog").remove();
    $("#feedlist").textContent = D.feeds.map((f) => (f[0] === f[1] ? f[0] : f[0] + "「" + f[1] + "」")).join("、");
    fillHosp();
    setHosp(D.hospitals.findIndex((h) => h.s === "三重県立総合医療センター"));
    if (pending) applySelection(pending);
    else render();
  })
  .catch((e) => { $("#prog").textContent = "データを読み込めませんでした（" + e.message + "）。"; });
