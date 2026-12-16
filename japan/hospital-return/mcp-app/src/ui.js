// 通院の帰り便ナビ: the screens, shared by the web page (src/web.js) and the MCP Apps view (src/view.js).
// mountUI(root, D, env) draws into root and returns { apply, setView, setEnv, render }.
// Inside a host the view starts as a compact card (at most 4-5 data points, one action) and shows the full tool in
// fullscreen, as the MCP Apps design guidelines ask: https://claude.com/docs/connectors/building/mcp-apps/design-guidelines
import {
  TY, FAST_TAIL, SLOTS, hm, pc, clean, htype, pname, sname, label, dests, inHosp, slotTable, destList, defDest,
  afterVisit, nearPharmacies, groups, avgW, ranking, shifts, arrivalBins, hourTable,
} from "../core.js";

export const VIEWS = ["yoyaku", "kyou", "jigyosha", "about"];
const VIEW_NAME = { yoyaku: "予約の時間を選ぶ", kyou: "診察のあと", jigyosha: "バス事業者向け", about: "データと計算" };
const VIEW_SHORT = { yoyaku: "予約を選ぶ", kyou: "診察のあと", jigyosha: "事業者向け", about: "データ" }; // under 560px
const WINS = [["600-780", "10〜13時"], ["660-840", "11〜14時"], ["720-900", "12〜15時"]];
const DEFAULT_HOSPITAL = "三重県立総合医療センター";

const esc = (s) => String(s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
const norm = (s) => String(s || "").normalize("NFKC").toLowerCase().replace(/\s+/g, "");
const clamp = (v, lo, hi) => Math.min(hi, Math.max(lo, v));
const ICON = {
  stop: '<circle cx="12" cy="7.5" r="4.5"/><path d="M12 12v9M8.5 21h7M9.8 7.5h4.4"/>',
  arrow: '<path d="M5 12h14M13 6l6 6-6 6"/>',
  chev: '<path d="M9 6l6 6-6 6"/>',
  search: '<circle cx="11" cy="11" r="6.5"/><path d="M16 16l4.5 4.5"/>',
  expand: '<path d="M14 4h6v6M20 4l-7 7M10 20H4v-6M4 20l7-7"/>',
  shrink: '<path d="M20 10h-6V4M14 10l7-7M4 14h6v6M10 14l-7 7"/>',
  check: '<path d="M5 12.5l4.5 4.5L19 7.5"/>',
};
const ico = (n) => '<svg class="ico" viewBox="0 0 24 24" aria-hidden="true">' + ICON[n] + "</svg>";
// facts on one line, separated by ・; a line never starts with the separator and breaks fall between facts
const chunks = (L, cls) => '<span class="chunks ' + (cls || "sub") + '">' + L.filter(Boolean).map((x) => "<span>" + x + "</span>").join("") + "</span>";
const num = (v, unit) => '<span class="num v">' + v + (unit ? "<small>" + unit + "</small>" : "") + "</span>";
// 15分以内に乗れる見込みの目安
const level = (p) => (p >= 0.6 ? ["go", "乗りやすい"] : p >= 0.3 ? ["", "待つこともある"] : ["wait", "待つことが多い"]);

export function mountUI(root, D, env = {}) {
  const E = { embedded: false, displayMode: "inline", canFullscreen: false, store: null, onContext: null, onFullscreen: null, onOpenLink: null, ...env };
  const st = { view: "yoyaku", h: null, pl: null, ty: null, mode: "full", tf: 30, slot: null, ft: 690, win: "660-840", jh: null, all: false, more: false, tt: false, picker: null, phAll: false, expanded: false };
  const hospList = D.hospitals.map((h, i) => ({ h, i })).filter((x) => x.h.t.length);
  const save = (k, v) => E.store && E.store.set(k, v);
  const load = (k) => (E.store ? E.store.get(k) : null);
  const H = () => D.hospitals[st.h];
  const tail = () => (st.mode === "fast" ? FAST_TAIL : st.tf);
  const compact = () => E.embedded && E.displayMode !== "fullscreen" && !st.expanded;
  let chart = null; // model for the arrival chart of the selected slot

  function setHosp(i, pl) {
    st.h = i;
    const h = D.hospitals[i], m = dests(D, h);
    st.ty = htype(h);
    const saved = load("d" + i);
    st.pl = pl != null && m.has(pl) ? pl : saved != null && m.has(saved) ? saved : defDest(D, h);
    st.slot = null;
    st.jh = i;
    st.phAll = false;
  }

  // ---------- 帰り道（病院 → 降りる停留所）と条件 ----------
  function boarding(a) {
    const c = new Map();
    for (const x of a) c.set(x.bs, (c.get(x.bs) || 0) + 1);
    const top = [...c.entries()].sort((x, y) => y[1] - x[1])[0];
    if (!top) return [];
    const w = a.find((x) => x.bs === top[0]).w;
    return ["のりば " + sname(D, top[0]) + (c.size > 1 ? " ほか" : ""), "歩いて約" + w + "分"];
  }
  function hoursText(h) {
    if (h.s1 == null && h.r1 == null) return "";
    return "外来の受付 " + (h.s1 != null ? hm(h.s1) : "") + "〜" + (h.r1 != null ? hm(h.r1) : "") + (h.pm ? "、午後も受付あり" : "、午後の受付なし");
  }
  function pickerItems(kind, q) {
    const n = norm(q);
    let L;
    if (kind === "h") {
      L = hospList.map(({ h, i }) => ({ v: i, name: clean(h.s), meta: h.b + "床・" + (h.a || "").replace(/^三重県/, "").replace(/[０-９0-9\-－ー‐　 ].*$/, ""), key: norm(h.s + h.n + h.a), sel: i === st.h, o: -h.b }));
      L.sort((x, y) => x.o - y.o);
    } else {
      L = destList(D, H()).sort((x, y) => y.n - x.n || x.ride - y.ride).map((x) => ({ v: x.pl, name: pname(D, x.pl), meta: "1日" + x.n + "便・約" + Math.round(x.ride) + "分", key: norm(pname(D, x.pl)), sel: x.pl === st.pl }));
    }
    if (n) return L.filter((x) => x.key.includes(n));
    return [...L.filter((x) => x.sel), ...L.filter((x) => !x.sel)]; // the current choice first
  }
  function pickerList(kind, q) {
    const L = pickerItems(kind, q), shown = L.slice(0, 8);
    if (!L.length) return '<li class="pk-more">見つかりません。名前の一部で探してください。</li>';
    return shown.map((x) => '<li><button type="button" role="option" aria-selected="' + x.sel + '" data-act="set-' + kind + '" data-v="' + x.v + '"><span class="pk-n">' + esc(x.name) + (x.sel ? ico("check") : "") + '</span><span class="pk-meta">' + esc(x.meta) + "</span></button></li>").join("")
      + (L.length > shown.length ? '<li class="pk-more">ほか' + (L.length - shown.length) + "か所。名前を入れると絞り込めます。</li>" : "");
  }
  function picker(kind) {
    if (st.picker !== kind) return "";
    const ph = kind === "h" ? "病院の名前や市町で探す" : "停留所の名前で探す";
    return '<div class="picker"><label class="pk-search">' + ico("search") + '<span class="sr">' + ph + '</span><input id="pk-q" type="search" data-kind="' + kind + '" placeholder="' + ph + '" autocomplete="off" enterkeyhint="search"></label><ul class="pk-list pk-' + kind + '" id="pk-list" role="listbox" aria-label="' + (kind === "h" ? "病院" : "降りる停留所") + '">' + pickerList(kind, "") + "</ul></div>";
  }
  function tripCard() {
    const h = H(), a = dests(D, h).get(st.pl), last = a[a.length - 1];
    const ride = Math.round(a.reduce((s, x) => s + (x.arr - x.dep), 0) / a.length);
    const row = (cls, cap, name, sub, kind) => '<div class="rt-row ' + cls + '"><span class="rt-node" aria-hidden="true"></span><div class="rt-text"><span class="cap">' + cap + '</span><strong class="rt-name">' + esc(name) + '</strong></div><button type="button" class="btn sm" data-act="pick" data-v="' + kind + '" data-fk="pick-' + kind + '" aria-expanded="' + (st.picker === kind) + '">' + (st.picker === kind ? "閉じる" : "変更") + "</button>" + chunks(sub.map(esc), "sub rt-sub") + picker(kind) + "</div>";
    const seg = (v, t, s) => '<button type="button" role="radio" aria-checked="' + (st.mode === v) + '" data-act="mode" data-v="' + v + '" data-fk="mode-' + v + '">' + t + "<small>" + s + "</small></button>";
    return '<section class="card trip" aria-label="帰り道">'
      + '<div class="route">' + row("from", "病院", clean(h.s), boarding(a), "h") + row("to", "降りる停留所（家の最寄り）", pname(D, st.pl), ["平日" + a.length + "便", "乗って約" + ride + "分", "最終 " + hm(last.dep) + "発"], "d") + "</div>"
      + '<div class="field"><span class="lab" id="lab-mode">診察のあと、病院を出るまで</span><div class="seg" role="radiogroup" aria-labelledby="lab-mode">' + seg("full", "会計と薬を病院で", st.tf + "分") + seg("fast", "後払い・薬は帰り道", FAST_TAIL + "分") + "</div></div>"
      + '<details class="more" data-det="more"' + (st.more ? " open" : "") + "><summary>" + ico("chev") + 'くわしい設定</summary><div class="stack">'
      + '<div class="field"><span class="lab">会計と薬を病院で済ませる時間</span><div class="stepper"><button type="button" data-act="tf" data-v="-5" data-fk="tf-" aria-label="5分短くする">−5</button><output class="num">' + st.tf + '分</output><button type="button" data-act="tf" data-v="5" data-fk="tf+" aria-label="5分長くする">+5</button></div></div>'
      + '<div class="field"><span class="lab" id="lab-ty">診察までの待ち時間（全国調査の、病院の種類ごとの分布）</span><div class="seg wrap" role="radiogroup" aria-labelledby="lab-ty">' + Object.entries(TY).map(([k, v]) => '<button type="button" role="radio" aria-checked="' + (st.ty === k) + '" data-act="ty" data-v="' + k + '" data-fk="ty-' + k + '">' + v.n.replace(/（.*/, "") + "<small>" + (v.n.match(/（(.*)）/) || ["", "　"])[1] + "</small></button>").join("") + "</div></div>"
      + "</div></details></section>";
  }

  // ---------- 予約の時間を選ぶ ----------
  function yoyakuModel() {
    const h = H(), T = tail();
    const tb = slotTable(D, h, st.pl, st.ty, T);
    const rec = tb.bestIn || tb.best;
    if (st.slot == null || !SLOTS.includes(st.slot)) st.slot = rec ? rec.S : 600;
    const cur = tb.R.find((x) => x.S === st.slot);
    const byDep = new Map();
    for (const [b, p] of cur.r.by) { const o = byDep.get(b.dep) || { b, p: 0 }; o.p += p; byDep.set(b.dep, o); }
    const likely = [...byDep.values()].sort((x, y) => y.p - x.p);
    const recTop = rec ? [...rec.r.by.entries()].sort((x, y) => y[1] - x[1])[0] : null;
    const altT = st.mode === "fast" ? st.tf : FAST_TAIL, alt = slotTable(D, h, st.pl, st.ty, altT);
    return { h, T, tb, rec, cur, likely, byDep, recTop, altRec: alt.bestIn || alt.best, dn: pname(D, st.pl) };
  }
  function heroYoyaku(m) {
    const { tb, rec, recTop, altRec, dn } = m;
    if (!rec) return '<section class="card hero"><p class="hero-lead">この時間帯の予約では、' + esc(dn) + "へ直通で帰れる便がほとんどありません。降りる停留所を変えてみてください。</p></section>";
    const [lv, lvText] = level(rec.r.p15), worst = tb.worstIn || tb.worst;
    const tips = [];
    if (tb.best && tb.best.S !== rec.S && tb.best.r.p15 > rec.r.p15 + 0.005) tips.push("受付時間の外ですが、" + hm(tb.best.S) + "に予約できる診療科なら、見込みは" + pc(tb.best.r.p15) + "です。");
    if (altRec) tips.push((st.mode === "fast" ? "会計と薬を病院で済ませる（" + st.tf + "分）と、おすすめは" : "後払いにして薬を帰り道で受け取ると、おすすめは") + hm(altRec.S) + "の予約で" + pc(altRec.r.p15) + "になります。" + '<button type="button" class="btn link" data-act="mode" data-v="' + (st.mode === "fast" ? "full" : "fast") + '">切り替えて見る</button>');
    return '<section class="card hero" aria-label="おすすめの予約"><div class="hero-top">'
      + '<div><span class="cap">おすすめの予約</span><div class="num hero-time">' + hm(rec.S) + "</div></div>"
      + '<div class="hero-side"><span class="cap">15分以内にバスに乗れる見込み</span><div class="hero-pct"><span class="num">' + Math.round(rec.r.p15 * 100) + '</span><span class="unit">%</span><span class="pill ' + lv + '">' + lvText + '</span></div><div class="meter go"><i style="width:' + Math.round(rec.r.p15 * 100) + '%"></i></div></div></div>'
      + '<p class="sub hero-sub">' + (recTop ? "いちばん乗りそうな便は<b>" + hm(recTop[0].dep) + "発</b>（" + esc(dn) + "に" + hm(recTop[0].arr) + "着）。" : "") + "停留所で待つのは平均" + Math.round(rec.r.ew) + "分。" + (worst && worst.S !== rec.S ? hm(worst.S) + "の予約だと、見込みは" + pc(worst.r.p15) + "に下がります。" : "") + "</p>"
      + (tips.length ? '<p class="tip">' + tips.join("<br>") + "</p>" : "") + "</section>";
  }
  function slotCard(m) {
    const { h, tb, rec } = m;
    const chip = ({ S, r, open }) => {
      const p = Math.round(r.p15 * 100), isRec = rec && S === rec.S;
      return '<button type="button" class="slot' + (isRec ? " rec" : "") + (open ? "" : " off") + '" role="radio" aria-checked="' + (S === st.slot) + '" data-act="slot" data-v="' + S + '" data-fk="slot-' + S + '" aria-label="' + hm(S) + "。15分以内に乗れる見込み" + p + "%" + (isRec ? "。おすすめ" : "") + (open ? "" : "。受付時間の外") + '"><span class="num t">' + hm(S) + '</span><span class="m"><span class="meter"><i style="width:' + p + '%"></i></span><span class="num">' + p + "%</span></span></button>";
    };
    const grp = (name, L) => '<div class="slot-grp"><span class="cap">' + name + '</span><div class="slot-row">' + L.map(chip).join("") + "</div></div>";
    const anyOff = tb.R.some((x) => !x.open);
    return '<section class="card"><div class="card-h"><h3 id="h-slots">予約の時間を選ぶ</h3><span class="sub">数字は、15分以内にバスに乗れる見込み</span></div>'
      + '<div class="slots" role="radiogroup" aria-labelledby="h-slots">' + grp("午前", tb.R.filter((x) => x.S < 720)) + grp("午後", tb.R.filter((x) => x.S >= 720)) + "</div>"
      + '<div class="legend"><span><i></i>おすすめ</span>' + (anyOff ? '<span><i class="dash"></i>受付時間の外（' + esc(hoursText(h)) + "）</span>" : hoursText(h) ? "<span>" + esc(hoursText(h)) + "</span>" : "") + "</div></section>";
  }
  function depRow(o, isTop) {
    const l = label(D, o.b.li), p = Math.round(o.p * 100);
    return '<li class="dep' + (isTop ? " top" : "") + '"><span class="num dep-t">' + hm(o.b.dep) + "<small>発</small>" + '<span class="arr">' + hm(o.b.arr) + "</span><small>着</small></span>"
      + '<span class="dep-r">' + esc(l.org) + " " + esc(l.route) + (l.hs ? " " + esc(l.hs) + "行き" : "") + '</span><span class="meter"><i style="width:' + p + '%"></i></span><span class="num dep-p">' + p + "%</span></li>";
  }
  function timetable(m) {
    const rows = hourTable(m.tb.a);
    return '<table class="tt"><tbody>' + rows.map((r) => '<tr><th scope="row">' + r.h + "<small>時</small></th><td>" + (r.trips.length ? r.trips.map((t) => {
      const o = m.byDep.get(t.dep), p = o ? o.p : 0;
      return '<span class="tt-m' + (p >= 0.02 ? " hot" + (p >= 0.5 ? " strong" : "") : "") + '"' + (p >= 0.02 ? ' style="--p:' + Math.round(p * 100) + '%" title="この便に乗る見込み ' + pc(p) + '"' : "") + ">" + String(t.dep % 60).padStart(2, "0") + "</span>";
    }).join("") : '<span class="tt-none">便なし</span>') + "</td></tr>").join("") + "</tbody></table>";
  }
  function detailCard(m) {
    const { cur, rec, likely, dn, T } = m, r = cur.r, top = likely.filter((o) => o.p >= 0.02).slice(0, 3);
    const pills = (rec && cur.S === rec.S ? '<span class="pill go">' + ico("check") + "おすすめ</span>" : "") + (cur.open ? "" : '<span class="pill wait">受付時間の外</span>');
    const stat = (cap, v, cls) => '<div class="stat ' + (cls || "") + '"><span class="cap">' + cap + "</span>" + v + "</div>";
    return '<section class="card"><div class="card-h"><h3><span class="num">' + hm(cur.S) + "</span> の予約なら</h3>" + pills + "</div>"
      + '<div class="stats">' + stat("15分以内に乗れる", num(Math.round(r.p15 * 100), "%")) + stat("停留所で待つ（平均）", isNaN(r.ew) ? num("—") : num(Math.round(r.ew), "分")) + stat("8割の人が着く時刻", num(r.q80 ? hm(r.q80) : "—")) + (r.none > 0.05 ? stat("帰りの便がない", num(Math.round(r.none * 100), "%"), "stop") : "") + "</div>"
      + '<h4 class="h-sec">乗りそうな便</h4>' + (top.length ? '<ol class="deps">' + top.map((o, i) => depRow(o, i === 0)).join("") + "</ol>" : '<p class="sub">この予約のあと、' + esc(dn) + "へ直通の便がありません。</p>")
      + '<h4 class="h-sec">のりばに着く時刻の見込みと、バスの発車</h4><div class="chart" id="chart" role="img" aria-label="' + hm(cur.S) + 'の予約で、のりばに着く時刻の見込みと、バスの発車時刻"></div>'
      + '<div class="legend"><span><i class="sq gray"></i>のりばに着く時刻の見込み</span><span><i class="sq"></i>ここで着けば、いちばん乗りそうな便に乗れる</span><span>縦の線はバスの発車と、その便に乗る見込み</span></div>'
      + '<p class="cap" style="margin-top:8px">診察までの待ち時間は' + TY[st.ty].n + "の全国の分布。診察のあと病院を出るまで" + T + "分、のりばまで歩く時間を足しています。</p>"
      + '<details class="more" data-det="tt"' + (st.tt ? " open" : "") + "><summary>" + ico("chev") + "のりばの時刻表（" + esc(dn) + "まで直通・平日）</summary>" + timetable(m) + '<p class="cap" style="margin-top:8px">色のついた便は、この予約で乗りそうな便です。</p></details></section>';
  }
  function viewYoyaku() {
    const m = yoyakuModel(), r = m.cur.r;
    const top = m.likely[0];
    chart = { S: m.cur.S, a: m.tb.a, ...arrivalBins(m.tb.a, m.cur.S, m.T, inHosp(st.ty)), byDep: m.byDep, topDep: top ? top.b.dep : null };
    ctx = "ユーザーは通院の帰り便ナビで「予約の時間を選ぶ」を見ている。病院：" + clean(m.h.s) + "、降りる停留所：" + m.dn + "、病院を出るまで" + m.T + "分。" + (m.rec ? "おすすめ " + hm(m.rec.S) + "（15分以内に乗れる見込み " + pc(m.rec.r.p15) + "）。" : "") + "選んでいる予約 " + hm(st.slot) + "：15分以内 " + pc(r.p15) + "、平均の待ち " + (isNaN(r.ew) ? "—" : Math.round(r.ew) + "分") + "。";
    return heroYoyaku(m) + slotCard(m) + detailCard(m);
  }
  function smooth(pts, base) {
    let d = "M" + pts[0][0].toFixed(1) + "," + pts[0][1].toFixed(1);
    for (let i = 0; i < pts.length - 1; i++) {
      const p0 = pts[Math.max(i - 1, 0)], p1 = pts[i], p2 = pts[i + 1], p3 = pts[Math.min(i + 2, pts.length - 1)];
      const c1 = [p1[0] + (p2[0] - p0[0]) / 6, Math.min(base, p1[1] + (p2[1] - p0[1]) / 6)];
      const c2 = [p2[0] - (p3[0] - p1[0]) / 6, Math.min(base, p2[1] - (p3[1] - p1[1]) / 6)];
      d += "C" + c1[0].toFixed(1) + "," + c1[1].toFixed(1) + " " + c2[0].toFixed(1) + "," + c2[1].toFixed(1) + " " + p2[0].toFixed(1) + "," + p2[1].toFixed(1);
    }
    return d + "Z";
  }
  function drawChart() {
    const box = root.querySelector("#chart");
    if (!box || !chart) return;
    const W = box.clientWidth;
    if (!W) return;
    const { S, a, bins, step, byDep, topDep } = chart, Hh = 210, base = Hh - 28, top = 58;
    const likely = [...byDep.values()].filter((o) => o.p >= 0.03).sort((x, y) => y.p - x.p);
    const x0 = S - 30, x1 = clamp(Math.max(S + 150, ...likely.map((o) => o.b.dep + 20)), S + 150, S + 330);
    const X = (t) => 4 + ((t - x0) / (x1 - x0)) * (W - 8);
    const vis = bins.filter((b) => b.t < x1);
    let s = '<svg viewBox="0 0 ' + W + " " + Hh + '" aria-hidden="true">';
    for (let t = Math.ceil(x0 / 60) * 60; t <= x1; t += 60) s += '<line class="ch-grid" x1="' + X(t).toFixed(1) + '" x2="' + X(t).toFixed(1) + '" y1="' + top + '" y2="' + base + '"/><text class="ch-ax" text-anchor="middle" x="' + clamp(X(t), 14, W - 14).toFixed(1) + '" y="' + (base + 19) + '">' + t / 60 + "時</text>";
    if (vis.length) {
      const mx = Math.max(...vis.map((b) => b.p)), Y = (p) => base - (p / mx) * (base - top);
      const path = (f) => smooth([[X(vis[0].t), base], ...vis.map((b) => [X(b.t + step / 2), Y(f(b))]), [Math.min(X(vis[vis.length - 1].t + step), W - 4), base]], base);
      s += '<path class="ch-area" d="' + path((b) => b.p) + '"/>';
      if (topDep != null) s += '<path class="ch-hit" d="' + path((b) => b.by.get(topDep) || 0) + '"/>';
    }
    s += '<line class="ch-base" x1="0" x2="' + W + '" y1="' + base + '" y2="' + base + '"/>';
    const seen = new Set(), placed = [];
    for (const t of a) {
      if (t.dep < x0 || t.dep > x1 || seen.has(t.dep)) continue;
      seen.add(t.dep);
      s += '<line class="ch-tick" x1="' + X(t.dep).toFixed(1) + '" x2="' + X(t.dep).toFixed(1) + '" y1="' + (base - 6) + '" y2="' + base + '"/>';
    }
    for (const o of likely.slice(0, 5)) {
      const x = X(o.b.dep);
      if (x > W - 2 || placed.some((q) => Math.abs(q - x) < 50)) continue;
      placed.push(x);
      const isTop = o.b.dep === topDep, xl = clamp(x, 24, W - 24), c = isTop ? " top" : "";
      s += '<line class="ch-pin' + c + '" x1="' + x.toFixed(1) + '" x2="' + x.toFixed(1) + '" y1="46" y2="' + base + '"/><circle class="ch-dot' + c + '" cx="' + x.toFixed(1) + '" cy="46" r="4"/>'
        + '<text class="ch-time' + c + '" text-anchor="middle" x="' + xl.toFixed(1) + '" y="17">' + hm(o.b.dep) + '</text><text class="ch-pct' + c + '" text-anchor="middle" x="' + xl.toFixed(1) + '" y="34">' + pc(o.p) + "</text>";
    }
    s += '<circle class="ch-appt" cx="' + X(S).toFixed(1) + '" cy="' + base + '" r="4.5"/><text class="ch-lab" text-anchor="end" x="' + (X(S) - 8).toFixed(1) + '" y="' + (base - 7) + '">予約</text>';
    box.innerHTML = s + "</svg>";
  }

  // ---------- 診察のあと ----------
  const ganttStep = (span) => (span > 300 ? 120 : span > 150 ? 60 : 30);
  function gantt(x, F, span) {
    const P = (min) => ((min / span) * 100).toFixed(2) + "%";
    let ticks = "";
    for (let t = Math.ceil((F + 1) / ganttStep(span)) * ganttStep(span); t < F + span; t += ganttStep(span)) ticks += '<i class="gt-tick" style="left:' + P(t - F) + '"></i>';
    if (!x.best) return '<div class="gt"><div class="gt-none">このあと、直通の便がありません</div></div>';
    const total = x.best.arr - F, sg = x.seg;
    const seg = (cls, min, name) => (min <= 0 ? "" : '<span class="sg ' + cls + '" style="width:' + ((min / total) * 100).toFixed(2) + '%" title="' + name + " " + min + '分"><span class="sg-t"><span class="sg-n">' + name + " </span>" + min + "分</span></span>");
    return '<div class="gt">' + ticks + '<div class="gt-bar" style="width:' + P(total) + '">' + seg("pay", sg.pay, x.k === "a" ? "会計と薬" : "手続き") + seg("walk", sg.walk, "歩く") + seg("wait", sg.wait, "待つ") + seg("ride", sg.ride, "バス") + "</div></div>";
  }
  function ganttAxis(F, span) {
    let s = "<span>" + hm(F) + "</span>";
    for (let t = Math.ceil((F + 1) / ganttStep(span)) * ganttStep(span); t < F + span; t += ganttStep(span)) {
      const f = (t - F) / span;
      if (f > 0.1) s += '<span' + (f > 0.94 ? ' class="end"' : "") + ' style="left:' + (f * 100).toFixed(2) + '%">' + hm(t) + "</span>";
    }
    return '<div class="gt-ax" aria-hidden="true">' + s + "</div>";
  }
  function kyouModel() {
    const h = H(), dn = pname(D, st.pl), sc = afterVisit(D, h, st.pl, st.ft, st.tf), [A, B] = sc;
    const arrs = sc.filter((x) => x.best).map((x) => x.best.arr);
    const span = arrs.length ? Math.max(...arrs) - st.ft : 60;
    const arr = B.best ? B.best.arr : null, ph = nearPharmacies(D, st.pl, arr);
    const gain = A.best && B.best ? A.best.arr - B.best.arr : null;
    const lead = A.best && B.best
      ? gain > 0 ? "薬を帰り道で受け取ると、" + esc(dn) + "に<em>" + gain + "分早く</em>着きます。" : "この時刻だと、どちらでも同じ便になります。"
      : B.best ? "病院で会計と薬を済ませると、<em class=\"late\">今日の便がなくなります</em>。帰り道で受け取れば" + hm(B.best.arr) + "に着きます。" : "この時刻のあと、" + esc(dn) + "へ直通の便がありません。";
    return { h, dn, sc, A, B, span, arr, ph, gain, lead };
  }
  function viewKyou() {
    const m = kyouModel(), { sc, span, ph, arr, dn } = m;
    const step = (v, t) => '<button type="button" data-act="ft" data-v="' + v + '" data-fk="ft' + v + '" aria-label="' + Math.abs(v) + "分" + (v < 0 ? "早く" : "遅く") + '">' + t + "</button>";
    const row = (x) => '<div class="cmp-row"><div class="cmp-h"><h4>' + esc(x.n) + '</h4><span class="sub">病院を出るまで' + x.t + "分</span>" + (x.best ? '<span class="num arr">' + hm(x.best.arr) + "<small>着</small></span>" : '<span class="pill stop">便なし</span>') + "</div>" + gantt(x, st.ft, span) + "</div>";
    const note = (x) => {
      if (!x.best) return '<div class="cmp-note"><h4>' + esc(x.n) + '</h4><p>' + hm(x.L) + "に病院を出ても、" + esc(dn) + "へ直通の便はもうありません。</p></div>";
      const l = label(D, x.best.li), rest = x.list.filter((t) => t !== x.best && t.dep > x.best.dep);
      return '<div class="cmp-note"><h4>' + esc(x.n) + "</h4><p>" + hm(x.L) + "に病院を出て、<b>" + hm(x.best.dep) + "発</b>に乗ります。のりばで待つのは" + x.seg.wait + "分。" + (rest.length ? "そのあとの便は" + rest.map((t) => hm(t.dep) + "発").join("、") + "。" : "この便が最終です。") + '</p><p class="cap">' + esc(sname(D, x.best.bs)) + "のりば・" + esc(l.org) + " " + esc(l.route) + (l.hs ? " " + esc(l.hs) + "行き" : "") + "</p></div>";
    };
    const openN = ph.filter((p) => p.open).length, shown = st.phAll ? ph : ph.slice(0, 5), any = sc.some((x) => x.best);
    ctx = "ユーザーは通院の帰り便ナビで「診察のあと」を見ている。病院：" + clean(m.h.s) + "、降りる停留所：" + dn + "、診察が終わった時刻 " + hm(st.ft) + "。" + sc.map((x) => x.n + "：" + (x.best ? hm(x.best.dep) + "発→" + hm(x.best.arr) + "着" : "便なし")).join("／") + "。";
    return '<section class="card when"><div><h3 class="h-sec" style="margin:0">診察が終わった時刻</h3><span class="cap">平日のダイヤで計算します</span></div><div class="stepper big">' + step(-15, "−15") + step(-5, "−5") + '<output class="num" aria-live="polite">' + hm(st.ft) + "</output>" + step(5, "+5") + step(15, "+15") + "</div></section>"
      + '<section class="card"><p class="hero-lead" style="margin-bottom:18px">' + m.lead + '</p><div class="cmp">' + sc.map(row).join("") + (any ? ganttAxis(st.ft, span) : "") + "</div>"
      + (any ? '<div class="legend"><span><i class="sq gray" style="opacity:1"></i>会計・手続き</span><span><i class="sq gray"></i>のりばまで歩く</span><span><i class="hatch"></i>のりばで待つ</span><span><i class="sq"></i>バスに乗っている</span></div>' : "")
      + '<div class="cmp-notes">' + sc.map(note).join("") + "</div></section>"
      + '<section class="card"><div class="card-h"><h3>' + esc(dn) + 'の近くの薬局</h3><span class="sub">600 m 以内・水曜の営業時間</span></div>'
      + (ph.length ? '<p class="sub" style="margin-bottom:14px">' + (arr != null ? "帰り道で受け取る場合、" + hm(arr) + "に停留所に着いて歩いて行く頃に、" + ph.length + "軒のうち<b>" + openN + "軒が開いています</b>。" : "") + '</p><ul class="phs">' + shown.map((p) => '<li class="ph"><span class="ph-n">' + esc(p.name) + "</span>" + (p.at == null ? "" : p.open ? '<span class="pill go">' + ico("check") + "着く頃 開いている</span>" : '<span class="pill">着く頃 閉まっている</span>') + '' + chunks([p.d + " m", "歩いて約" + Math.max(1, Math.round(p.d / 60)) + "分", p.wk.length ? p.wk.map(([s, e]) => hm(s) + "〜" + hm(e)).join("、") : "水曜の営業時間の登録なし"]) + "</li>").join("") + "</ul>"
        + (ph.length > shown.length ? '<button type="button" class="btn sm" style="margin-top:12px" data-act="ph-all">残りの' + (ph.length - shown.length) + "軒も見る</button>" : "") : '<p class="sub">600 m 以内に薬局がありません。</p>')
      + '<p class="callout" style="margin-top:16px">薬を帰り道で受け取るには、処方箋を先に薬局へ送る方法（電子処方箋、ファクス、薬局のアプリなど）を、病院と薬局に確かめてください。</p></section>';
  }

  // ---------- バス事業者向け ----------
  function tl(a, A, B, mv) {
    const x0 = A - 60, x1 = B + 90, P = (t) => (((t - x0) / (x1 - x0)) * 100).toFixed(2) + "%";
    let s = '<i class="tl-win" style="left:' + P(A) + ";width:" + (((B - A) / (x1 - x0)) * 100).toFixed(2) + '%"></i><i class="tl-base"></i>';
    for (let t = Math.ceil(x0 / 60) * 60 + (x0 % 60 === 0 ? 60 : 0); t < x1; t += 60) s += '<span style="left:' + P(t) + '">' + t / 60 + "時</span>";
    for (const t of a) {
      if (t.dep < x0 || t.dep > x1) continue;
      if (mv && t === mv.t) {
        const nd = t.dep + mv.dd, lo = Math.min(t.dep, nd), hi = Math.max(t.dep, nd);
        s += '<b class="old" style="left:' + P(t.dep) + '"></b><i class="mv" style="left:' + P(lo) + ";width:" + (((hi - lo) / (x1 - x0)) * 100).toFixed(2) + '%"></i><b class="new" style="left:' + P(nd) + '"></b>';
      } else s += '<b style="left:' + P(t.dep) + '"></b>';
    }
    return '<div class="tl" aria-hidden="true">' + s + "</div>";
  }
  function distBar(L) {
    const cuts = [10, 20, 30, 60, Infinity], names = ["10分以内", "〜20分", "〜30分", "〜60分", "60分超"], cnt = cuts.map(() => 0);
    for (const y of L) cnt[cuts.findIndex((c) => y.b.w <= c)]++;
    return '<div><div class="dist" role="img" aria-label="平均の待ちごとの病院の数。' + names.map((n, i) => n + " " + cnt[i] + "か所").join("、") + '">' + cnt.map((c, i) => (c ? '<i class="w' + (i + 1) + '" style="flex:' + c + '">' + c + "</i>" : "")).join("") + '</div><div class="legend dist-l" aria-hidden="true">' + cnt.map((c, i) => (c ? '<span><i class="sq w' + (i + 1) + '"></i>' + names[i] + "</span>" : "")).join("") + "</div></div>";
  }
  function jigModel() {
    const [A, B] = st.win.split("-").map(Number), L = ranking(D, A, B);
    if (st.jh == null || !L.find((x) => x.i === st.jh)) st.jh = L[0].i;
    const big = L.filter((x) => x.h.b >= 200), x = L.find((y) => y.i === st.jh);
    return { A, B, L, x, sh: shifts(x.b, A, B), over: L.filter((y) => y.b.w > 30).length, big: big.length, bigOver: big.filter((y) => y.b.w > 30).length, gap90: L.filter((y) => y.b.gap >= 90).length, winName: WINS.find((w) => w[0] === st.win)[1] };
  }
  function jigDetail(m) {
    const { A, B, x, sh } = m, h = x.h, b = x.b;
    const stat = (cap, v, cls) => '<div class="stat ' + (cls || "") + '"><span class="cap">' + cap + "</span>" + v + "</div>";
    let s = '<section class="card jd" id="jd"><div class="card-h"><h3>' + esc(clean(h.s)) + '</h3><span class="sub">' + (h.b ? h.b + "床・" : "") + esc(pname(D, b.pl)) + " 方面がいちばん便利</span></div>"
      + '<div class="stats">' + stat("乗るまでの平均の待ち", num(Math.round(b.w), "分"), b.w > 30 ? "stop" : "") + stat("この時間帯の便", num(b.n, "本")) + stat("いちばん長い空き", num(b.gap, "分")) + "</div>"
      + '<h4 class="h-sec">1便だけずらすと</h4>';
    if (sh.length) {
      const mv = sh[0], l = label(D, mv.t.li);
      s += '<div class="shift"><span class="num from">' + Math.round(b.w) + "<small>分</small></span>" + ico("arrow") + '<span class="num to">' + Math.round(mv.w) + '<small>分</small></span><span class="pill go">平均の待ち −' + Math.round(b.w - mv.w) + "分</span></div>"
        + '<p class="sub" style="margin:8px 0 12px"><b>' + hm(mv.t.dep) + "発</b>（" + esc(l.org) + " " + esc(l.route) + "）を<b>" + hm(mv.t.dep + mv.dd) + "発</b>に動かした場合。</p>" + tl(b.a, A, B, mv)
        + '<div class="legend"><span><i class="dash"></i>今の発車</span><span><i class="sq"></i>動かした発車</span><span>うすい帯は、病院を出る時間帯</span></div>'
        + (sh.length > 1 ? '<p class="sub" style="margin-top:10px">ほかの案：' + sh.slice(1).map((z) => hm(z.t.dep) + "発を" + hm(z.t.dep + z.dd) + "発にすると" + Math.round(z.w) + "分").join("、") + "。</p>" : "");
    } else s += '<p class="sub">1本を前後60分の範囲で動かしても、平均の待ちはほとんど縮みません。</p>';
    const g = [...groups(D, h).entries()].sort((p, q) => q[1].length - p[1].length).slice(0, 4);
    s += '<h4 class="h-sec">方面ごとの発車</h4><div class="dirs">' + g.map(([pl, a]) => '<div><div class="dir-h"><b>' + esc(pname(D, pl)) + ' 方面</b><span class="cap">1日' + a.length + "便・この時間帯の平均の待ち " + Math.round(avgW(a.map((t) => t.lv), A, B)) + "分</span></div>" + tl(a, A, B, null) + "</div>").join("") + "</div></section>";
    return s;
  }
  function viewJig() {
    const m = jigModel(), { L, x, sh } = m;
    const stat = (cap, v, cls) => '<div class="stat ' + (cls || "") + '"><span class="cap">' + cap + "</span>" + v + "</div>";
    const LL = st.all ? L : L.slice(0, 20), mx = Math.max(...L.map((y) => y.b.w));
    ctx = "ユーザーは通院の帰り便ナビで「バス事業者向け」を見ている。選んでいる病院：" + clean(x.h.s) + "（" + pname(D, x.b.pl) + "方面、平均の待ち " + Math.round(x.b.w) + "分）。" + (sh.length ? "1便ずらし案：" + hm(sh[0].t.dep) + "発を" + hm(sh[0].t.dep + sh[0].dd) + "発に→平均" + Math.round(sh[0].w) + "分。" : "");
    return '<section class="card"><div class="card-h"><h3 id="lab-win">昼の帰りの便が薄い病院</h3><span class="sub">病院を出てから、バスに乗るまでの平均の待ち</span></div>'
      + '<div class="field" style="margin-bottom:16px"><span class="lab">診察が終わって病院を出る時間帯</span><div class="seg" role="radiogroup" aria-label="病院を出る時間帯">' + WINS.map(([v, t]) => '<button type="button" role="radio" aria-checked="' + (st.win === v) + '" data-act="win" data-v="' + v + '" data-fk="win-' + v + '">' + t + "</button>").join("") + "</div></div>"
      + '<div class="stats rows-sm">' + stat("平均30分を超える病院", num(m.over, " / " + L.length + "か所"), "stop") + stat("そのうち200床以上", num(m.bigOver, " / " + m.big + "か所")) + stat("90分以上、便が空く病院", num(m.gap90, "か所")) + "</div>"
      + '<h4 class="h-sec">平均の待ちごとの病院の数</h4>' + distBar(L)
      + '<p class="cap" style="margin-top:12px">いちばん便利な方面（病院の次に止まる停留所が同じ便のまとまり）で、病院を出る時刻が' + m.winName + "に均等に散らばるとして計算。のりばまで歩く時間は引いてあります。</p></section>"
      + '<div class="jig">' + jigDetail(m)
      + '<section class="card"><div class="card-h"><h3>待ち時間の長い順</h3><span class="sub">押すと、その病院の発車を表示</span></div><ol class="rk">' + LL.map((y, k) => '<li><button type="button" class="rk-i" data-act="jh" data-v="' + y.i + '" data-fk="jh-' + y.i + '" aria-current="' + (y.i === st.jh) + '"><span class="num rk-no">' + (k + 1) + '</span><span class="rk-n">' + esc(clean(y.h.s)) + '</span><span class="num rk-w' + (y.b.w > 30 ? " over" : "") + '">' + Math.round(y.b.w) + '<small>分</small></span>' + chunks([y.h.b ? y.h.b + "床" : "", esc(pname(D, y.b.pl)) + " 方面", "この時間帯 " + y.b.n + "便", "最長の空き " + y.b.gap + "分"], "rk-s") + '<span class="meter rk-b' + (y.b.w > 30 ? " stop" : "") + '"><i style="width:' + Math.round((y.b.w / mx) * 100) + '%"></i></span></button></li>').join("") + "</ol>"
      + (!st.all && L.length > 20 ? '<button type="button" class="btn sm" style="margin-top:12px" data-act="all">残りの' + (L.length - 20) + "か所も見る</button>" : "") + "</section></div>";
  }

  // ---------- データと計算 ----------
  function viewAbout() {
    ctx = "ユーザーは通院の帰り便ナビで「データと計算」を見ている。";
    const a = (href, t) => '<a href="' + href + '" target="_blank" rel="noopener">' + t + "</a>";
    return '<div class="about"><section class="card"><div class="prose"><h3 style="margin-top:0">何を計算しているか</h3>'
      + "<p>予約の時刻に、診察までの待ち時間と診察の時間（どちらも分布）、会計と薬の時間、のりばまで歩く時間を足して、のりばに着く時刻の分布を作ります。その分布と、病院の近く（300 m 以内）から出て降りる停留所まで直通で行く便の時刻を突き合わせ、どの便に乗るか、のりばで何分待つかを確率で出します。</p>"
      + "<p>待ち時間は令和5年受療行動調査の外来の「診察等までの待ち時間」を病院の種類別に使い、2〜3時間と3時間以上の割合は総数の比で分けました（「不詳」は除いて割り直し）。診察時間も同じ調査の分布です。予約の時刻に受付した前提で、病院ごとの実際の待ち時間ではありません。</p>"
      + "<p>のりばまで歩く時間は、病院の代表点から停留所までの直線距離を毎分50 mで歩き、建物を出るのに2分足したものです。出発が遅くても先に着く便があれば、そちらを選びます。</p>"
      + "<p>おすすめの予約は、医療情報ネットに載っている外来の受付時間の中から選びます。午後の受付がない病院では午後の枠を点線で示しますが、予約制の診療科では午後に予約できる場合があります。</p>"
      + "<h3>事業者向けの画面</h3><p>病院を出る時刻が選んだ3時間に均等に散らばるとして、病院の次に止まる停留所が同じ便のまとまりごとに平均の待ちを出し、いちばん短い方面をその病院の値にしています。1便ずらしは、その方面の10時〜15時発の便を1本だけ前後60分の範囲で5分刻みに動かした場合の試算で、車両や乗務員の運用、ほかの停留所の利用者への影響は見ていません。</p></div></section>"
      + '<section class="card"><div class="prose"><h3 style="margin-top:0">入っていないもの</h3><ul><li>平日（2026年12月16日 水曜）のダイヤだけです。土曜・休日は入っていません。</li><li>近鉄とJRの列車は入っていません（GTFSデータリポジトリにないため）。伊勢鉄道は入っています。</li><li>病院の送迎バス、予約制の乗合交通、乗り換えのある帰り方は入っていません。</li><li>薬局の営業時間は医療情報ネットの水曜の値です。臨時休業などは反映されません。</li></ul>'
      + "<h3>使ったデータ</h3><ul><li>医療情報ネット（ナビイ）オープンデータ、2026年6月1日時点（厚生労働省、公共データ利用規約 第1.0版）。病院の位置・病床数・外来受付時間、薬局の位置・営業時間を加工して使用。" + a("https://www.mhlw.go.jp/stf/seisakunitsuite/bunya/kenkou_iryou/iryou/newpage_43373.html", "配布ページ") + "</li><li>令和5年受療行動調査（厚生労働省）。" + a("https://www.mhlw.go.jp/toukei/list/34-17.html", "調査のページ") + "</li><li>GTFS-JP（" + a("https://gtfs-data.jp/", "GTFSデータリポジトリ") + "経由、各事業者・自治体、CC BY 4.0）。三重県の" + D.feeds.length + "フィードを加工して使用：" + esc(D.feeds.map((f) => (f[0] === f[1] ? f[0] : f[0] + "「" + f[1] + "」")).join("、")) + "</li></ul></div></section></div>";
  }

  // ---------- チャットの中の小さいカード（MCP Apps の inline） ----------
  // One answer, at most five data points, one action. Picking another hospital or stop is left to the chat.
  function inlineCard() {
    const h = H(), dn = pname(D, st.pl), a = dests(D, h).get(st.pl), last = a[a.length - 1];
    const route = (facts) => '<div class="ic-route"><div class="ic-od"><span>' + esc(clean(h.s)) + "</span>" + ico("arrow") + "<span>" + esc(dn) + "</span></div>" + chunks(facts) + "</div>";
    const fact = (k, v, u) => '<div class="ic-fact"><span>' + k + "</span><b>" + v + (u ? "<small>" + u + "</small>" : "") + "</b></div>";
    const foot = '<div class="ic-foot"><span class="sub">病院や停留所を変えるときは、チャットで伝えてください。</span><button type="button" class="btn primary" data-act="expand" data-fk="expand">' + ico("expand") + "くわしく見る</button></div>";
    let body;
    if (st.view === "kyou") {
      const m = kyouModel(), openN = m.ph.filter((p) => p.open).length;
      viewKyou();
      body = route(["診察が" + hm(st.ft) + "に終わった場合"]) + '<p class="hero-lead">' + m.lead + "</p>"
        + '<div class="cmp">' + m.sc.map((x) => '<div class="cmp-row"><div class="cmp-h"><h4>' + (x.k === "a" ? "会計と薬を病院で" : "後払い・薬は帰り道") + '</h4><span class="sub">' + x.t + "分</span>" + (x.best ? '<span class="num arr">' + hm(x.best.arr) + "<small>着</small></span>" : '<span class="pill stop">便なし</span>') + "</div>" + gantt(x, st.ft, m.span) + "</div>").join("") + ganttAxis(st.ft, m.span) + "</div>"
        + '<div class="legend"><span><i class="hatch"></i>のりばで待つ</span><span><i class="sq"></i>バスに乗っている</span>' + (m.arr != null && m.ph.length ? "<span>着く頃に開いている薬局 " + openN + "軒</span>" : "") + "</div>";
    } else if (st.view === "jigyosha") {
      const m = jigModel(), b = m.x.b, mv = m.sh[0];
      viewJig();
      body = '<div class="ic-route"><div class="ic-od"><span>昼（' + m.winName + "）の帰りの便</span></div>" + chunks(["病院を出てから、バスに乗るまでの平均の待ち"]) + "</div>"
        + '<p class="hero-lead">平均30分を超える病院は、<em class="late">' + m.L.length + "か所のうち" + m.over + "か所</em>。</p>" + distBar(m.L)
        + '<div class="ic-facts">' + fact(esc(clean(m.x.h.s)) + "（" + esc(pname(D, b.pl)) + " 方面）", Math.round(b.w), "分") + (mv ? fact(hm(mv.t.dep) + "発を" + hm(mv.t.dep + mv.dd) + "発にずらすと", Math.round(mv.w), "分") : "") + "</div>";
    } else {
      const m = yoyakuModel(), { rec, recTop, tb } = m;
      viewYoyaku();
      if (!rec) body = route(["平日の直通 " + a.length + "便"]) + '<p class="hero-lead">この時間帯の予約では、直通で帰れる便がほとんどありません。</p>';
      else {
        const mx = Math.max(0.05, ...tb.R.map((x) => x.r.p15));
        body = route(["平日の直通 " + a.length + "便", "最終 " + hm(last.dep) + "発", st.mode === "fast" ? "後払いで薬は帰り道" : "会計と薬を病院で（" + st.tf + "分）"])
          + '<div class="ic-hero"><div><span class="cap">おすすめの予約</span><div class="num hero-time">' + hm(rec.S) + '</div></div><div class="ic-facts">' + fact("15分以内にバスに乗れる見込み", Math.round(rec.r.p15 * 100), "%") + fact("停留所で待つ（平均）", Math.round(rec.r.ew), "分") + (recTop ? fact("いちばん乗りそうな便", hm(recTop[0].dep), "発") : "") + "</div></div>"
          + '<div class="strip"><span class="cap">予約の時間ごとの乗りやすさ（緑がおすすめ）</span><div class="strip-b" role="img" aria-label="' + tb.R.map((x) => hm(x.S) + " " + pc(x.r.p15)).join("、") + '">' + tb.R.map((x) => '<i class="' + (x.S === rec.S ? "rec" : x.open ? "" : "off") + '" style="height:' + Math.max(6, Math.round((x.r.p15 / mx) * 100)) + '%"></i>').join("") + '</div><div class="strip-x" aria-hidden="true"><span>' + hm(SLOTS[0]) + "</span><span>12:00</span><span>" + hm(SLOTS[SLOTS.length - 1]) + "</span></div></div>";
      }
    }
    return '<section class="card ic">' + body + foot + "</section>";
  }

  // ---------- 全体 ----------
  let ctx = "";
  function tabs() {
    const name = (v) => (VIEW_SHORT[v] === VIEW_NAME[v] ? VIEW_NAME[v] : '<span class="t-l">' + VIEW_NAME[v] + '</span><span class="t-s">' + VIEW_SHORT[v] + "</span>");
    const item = (v) => (E.embedded
      ? '<button type="button" data-act="view" data-v="' + v + '" data-fk="tab-' + v + '"' + (st.view === v ? ' aria-current="page"' : "") + ">" + name(v) + "</button>"
      : '<a href="#' + v + '"' + (st.view === v ? ' aria-current="page"' : "") + ">" + name(v) + "</a>");
    return '<nav class="tabs" aria-label="画面">' + VIEWS.map(item).join("") + "</nav>";
  }
  function html() {
    if (compact()) return inlineCard();
    const rail = st.view === "yoyaku" || st.view === "kyou";
    const view = st.view === "kyou" ? viewKyou() : st.view === "jigyosha" ? viewJig() : st.view === "about" ? viewAbout() : viewYoyaku();
    const bar = E.embedded
      ? '<header class="kb-bar"><div class="kb-wrap">' + tabs() + (st.expanded ? '<button type="button" class="btn sm" style="margin-left:auto" data-act="collapse" data-fk="collapse">' + ico("shrink") + "小さく戻す</button>" : "") + "</div></header>"
      : '<header class="kb-bar has-brand"><div class="kb-wrap"><div class="brand"><span class="brand-mark">' + ico("stop") + '</span><div><h1>通院の帰り便ナビ</h1><span class="cap">三重県の病院' + hospList.length + "か所と、平日のバス時刻表で試算</span></div></div>" + tabs() + "</div></header>";
    return '<div class="kb">' + bar + '<div class="kb-wrap"><div class="kb-body' + (rail ? " has-rail" : "") + '">' + (rail ? '<aside class="kb-rail">' + tripCard() + "</aside>" : "") + '<main class="kb-main">' + view + "</main></div></div>"
      + '<footer class="kb-foot"><div class="kb-wrap">試作版です。実際の時刻は各事業者の時刻表で、薬の受け取り方は病院と薬局で確かめてください。</div></footer></div>';
  }
  function render() {
    const fk = document.activeElement && root.contains(document.activeElement) ? document.activeElement.dataset.fk : null;
    root.innerHTML = html();
    if (fk) { const el = root.querySelector('[data-fk="' + fk + '"]'); if (el) el.focus({ preventScroll: true }); }
    drawChart();
    if (E.onContext) E.onContext(ctx);
  }

  root.addEventListener("click", (e) => {
    const link = e.target.closest("a[href^='http']");
    if (link && E.onOpenLink) { e.preventDefault(); E.onOpenLink(link.href); return; }
    const b = e.target.closest("[data-act]");
    if (!b || !root.contains(b)) return;
    const v = b.dataset.v;
    switch (b.dataset.act) {
      case "view": st.view = v; st.picker = null; break;
      case "pick": st.picker = st.picker === v ? null : v; break;
      case "set-h": setHosp(+v); st.picker = null; save("h", st.h); break;
      case "set-d": st.pl = +v; st.slot = null; st.picker = null; st.phAll = false; save("d" + st.h, st.pl); break;
      case "mode": st.mode = v; st.slot = null; save("mode", v); break;
      case "tf": st.tf = clamp(st.tf + +v, 10, 90); st.slot = null; save("tf", st.tf); break;
      case "ty": st.ty = v; st.slot = null; break;
      case "slot": st.slot = +v; break;
      case "ft": st.ft = clamp(st.ft + +v, 7 * 60, 19 * 60); st.phAll = false; break;
      case "win": st.win = v; break;
      case "jh": st.jh = +v; break;
      case "all": st.all = true; break;
      case "ph-all": st.phAll = true; break;
      case "collapse": st.expanded = false; break;
      case "expand":
        // fullscreen when the host offers it; otherwise the full tool opens in place
        if (E.canFullscreen && E.onFullscreen) { E.onFullscreen().then((ok) => { if (!ok) { st.expanded = true; render(); } }); return; }
        st.expanded = true; break;
      default: return;
    }
    render();
    if (b.dataset.act === "pick" && st.picker) { const q = root.querySelector("#pk-q"); if (q) q.focus({ preventScroll: true }); }
    if (b.dataset.act === "jh") { const jd = root.querySelector("#jd"); if (jd && jd.getBoundingClientRect().top < 0) jd.scrollIntoView({ block: "start" }); }
  });
  // the search box only redraws its list, so that Japanese input (IME composition) is not interrupted
  root.addEventListener("input", (e) => {
    if (e.target.id !== "pk-q") return;
    root.querySelector("#pk-list").innerHTML = pickerList(e.target.dataset.kind, e.target.value);
  });
  root.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && st.picker) { const k = st.picker; st.picker = null; render(); const b = root.querySelector('[data-fk="pick-' + k + '"]'); if (b) b.focus(); return; }
    if (e.key === "Enter" && e.target.id === "pk-q" && !e.isComposing) { const first = root.querySelector("#pk-list button"); if (first) first.click(); return; }
    const r = e.target.closest('[role="radio"]');
    if (!r || !["ArrowRight", "ArrowLeft", "ArrowDown", "ArrowUp"].includes(e.key)) return;
    const all = [...r.closest('[role="radiogroup"]').querySelectorAll('[role="radio"]')], i = all.indexOf(r);
    const n = all[(i + (e.key === "ArrowRight" || e.key === "ArrowDown" ? 1 : -1) + all.length) % all.length];
    e.preventDefault();
    n.focus();
    n.click();
  });
  root.addEventListener("toggle", (e) => {
    const k = e.target.dataset && e.target.dataset.det;
    if (k) st[k] = e.target.open;
  }, true);
  new ResizeObserver(drawChart).observe(root);

  // ---------- 初期値 ----------
  const m = load("mode"), tf = load("tf"), sh = load("h");
  if (m === "fast" || m === "full") st.mode = m;
  if (tf >= 10 && tf <= 90) st.tf = tf;
  setHosp(sh != null && D.hospitals[sh] && D.hospitals[sh].t.length ? sh : D.hospitals.findIndex((h) => h.s === DEFAULT_HOSPITAL));

  return {
    render,
    setView(v) { if (VIEWS.includes(v) && v !== st.view) { st.view = v; st.picker = null; render(); } },
    setEnv(p) { const was = E.displayMode; Object.assign(E, p); if (was === "fullscreen" && E.displayMode !== "fullscreen") st.expanded = false; render(); },
    // a selection from the server's tool result (structuredContent of kaeri_plan)
    apply(sc) {
      if (!sc) return;
      if (sc.h != null && D.hospitals[sc.h] && D.hospitals[sc.h].t.length) setHosp(sc.h, sc.pl);
      if (sc.ty && TY[sc.ty]) st.ty = sc.ty;
      if (sc.mode === "fast" || sc.mode === "full") st.mode = sc.mode;
      if (sc.tf) st.tf = clamp(sc.tf, 5, 120);
      if (sc.slot != null && SLOTS.includes(sc.slot)) st.slot = sc.slot;
      if (sc.ft != null) st.ft = sc.ft;
      if (VIEWS.includes(sc.view)) st.view = sc.view;
      render();
    },
  };
}

// 読み込み中の骨組み（データが届く前に、できあがりと同じ形で見せる）
export function skeleton(compact) {
  const card = '<div class="card stack"><div class="sk l1"></div><div class="sk l2"></div><div class="sk l3"></div><div class="sk l4"></div></div>';
  return compact ? card : '<div class="kb"><div class="kb-wrap"><div class="kb-body" style="padding-top:16px">' + card + card + "</div></div></div>";
}
