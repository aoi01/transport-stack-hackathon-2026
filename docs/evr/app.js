/* 既存バス路線の EV 化シミュレータ: 画面（地図と 4 つのパネル）。計算は sim.js、グラフは charts.js。
 *
 * 地図は Leaflet（https://leafletjs.com/reference.html）。外のタイルは使わず、線はすべて canvas に描く
 * （L.canvas と preferCanvas: https://leafletjs.com/reference.html#canvas）。
 * 画面の状態は S に持ち、ページが新しい版に入れ替わっても戻せるよう window.claude.hot に渡す。
 */
(function () {
  "use strict";
  const Sim = window.EVRSim, Ch = window.EVRCharts;
  const CITIES = window.EVR_CITIES || [];
  const $ = (id) => document.getElementById(id);
  const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
  const fmt = (v, d = 0) => (v == null || !Number.isFinite(v) ? "―" : v.toLocaleString("ja-JP", { minimumFractionDigits: d, maximumFractionDigits: d }));
  const pct = (v, d = 0) => (v == null || !Number.isFinite(v) ? "―" : (v * 100).toFixed(d) + "%");
  const hm = (min) => { const m = Math.round(min); return `${Math.floor(m / 60)}:${String(m % 60).padStart(2, "0")}`; };
  const cssVar = (name) => getComputedStyle(document.documentElement).getPropertyValue(name).trim();
  /** 金額を「12.3 億円」「4,560 万円」の形にする。 */
  function yenParts(v, sign) {
    if (v == null || !Number.isFinite(v)) return ["―", ""];
    const a = Math.abs(v), s = v < 0 ? "−" : sign && v > 0 ? "+" : "";
    return a >= 1e8 ? [s + fmt(a / 1e8, a >= 1e10 ? 0 : 1), "億円"] : [s + fmt(a / 1e4), "万円"];
  }
  const yen = (v, sign) => yenParts(v, sign).join(" ").trim();
  const yenHtml = (v, sign) => { const [n, u] = yenParts(v, sign); return `${n}<small>${u}</small>`; };

  const TABS = ["overview", "route", "depot", "data"];
  const CATS = ["A", "B", "C", "D", "R"];
  const CAT = {
    A: "いまの運用のまま置き換えられる",
    B: "昼に営業所で充電すれば置き換えられる",
    C: "折り返し場の充電器があれば置き換えられる",
    D: "電池が足りない",
    R: "この車両では通れない道がある",
  };
  const CAT_VAR = { A: "--cat-a", B: "--cat-b", C: "--cat-c", D: "--cat-d", R: "--cat-r" };
  const STATUS = {
    ok: { label: "置き換えられる", short: "置き換えられる", v: "--cat-a", rank: 3 },
    partly: { label: "一部の車は電池が足りない", short: "一部は足りない", v: "--cat-c", rank: 2 },
    hard: { label: "半分以上は電池が足りない", short: "半分以上が足りない", v: "--cat-d", rank: 1 },
    road: { label: "通れない道がある", short: "通れない道", v: "--cat-r", rank: 0 },
    none: { label: "平日は走らない", short: "平日は走らない", v: "--line-2", rank: 4 },
  };
  const BOLT = '<svg viewBox="0 0 10 14" width="8" height="11" aria-hidden="true"><path d="M6 0 0 8h4l-1 6 6-8H5z" fill="currentColor"></path></svg>';

  // ---------------------------------------------------------------- 状態
  let S = { city: null, tab: "overview", P: {}, route: null, pat: null, block: null, depot: 0,
    show: { flags: false, chargers: false, subs: false }, q: "", sort: "hard", tbl: {}, prop: null, allBlocks: false };
  let D = null, M = null, R = null;         // データ、下ごしらえ済みのモデル、計算の結果
  let ptsCache = [];                          // 経路の線（復号したもの）
  let map = null, layers = null, lines = [];
  let pending = false;

  const params = () => S.P;
  const vehicle = () => R.V;
  const routeName = (r) => D.routes[r].name;
  const termName = (t) => (t >= 0 && D.terminals[t] ? D.terminals[t].name : "営業所");
  const patPts = (pi) => ptsCache[pi] || (ptsCache[pi] = D.patterns[pi].line ? Sim.decodePolyline(D.patterns[pi].line) : []);
  /** 系統の経路のうち地図や表に出すもの（平日に走る系統は、平日に走る経路だけ）。 */
  function routePats(r) {
    const rt = D.routes[r];
    const wk = rt.pat.filter((pi) => D.patterns[pi].n[0] > 0);
    return wk.length ? wk : rt.pat;
  }

  // ---------------------------------------------------------------- 読み込み
  function loadScript(src) {
    return new Promise((res, rej) => {
      const s = document.createElement("script");
      s.src = src; s.onload = () => res(); s.onerror = () => rej(new Error(src));
      document.head.appendChild(s);
    });
  }
  async function loadCity(key) {
    const order = [key, ...CITIES.map((c) => c.key)].filter((k, i, a) => k && a.indexOf(k) === i);
    for (const k of order) {
      const c = CITIES.find((x) => x.key === k);
      if (!c) continue;
      try {
        if (!(window.EVR_DATA && window.EVR_DATA[k])) await loadScript(c.file);
      } catch (e) { continue; }
      if (!(window.EVR_DATA && window.EVR_DATA[k])) continue;
      if (c.basemap && !window[c.basemap.global]) { try { await loadScript(c.basemap.file); } catch (e) { /* 下地なしで続ける */ } }
      setCity(c);
      return;
    }
    $("city-line").textContent = "データを読み込めませんでした。data フォルダに都市のデータがあるか確かめてください。";
  }
  function setCity(c) {
    D = window.EVR_DATA[c.key];
    M = Sim.prepare(D);
    ptsCache = [];
    if (S.city !== c.key) { S.route = null; S.pat = null; S.block = null; S.depot = 0; S.prop = null; S.P = Object.assign({}, S.P, { terminals: [], scope: {} }); }
    S.city = c.key;
    if (S.route != null && !D.routes[S.route]) S.route = null;
    if (!D.depots[S.depot]) S.depot = 0;
    const wk = D.days.weekday;
    $("city-line").textContent = `${D.operator}　平日 ${fmt(wk.trips)} 便・${D.routes.length} 系統（${wk.date.slice(0, 4)} 年 ${+wk.date.slice(4, 6)} 月のダイヤ）`;
    const b = $("banner");
    b.hidden = c.key !== "sample";
    b.textContent = "いま表示しているのは、動作確認用の作りものの町です。実在の都市のデータではありません。";
    buildMap(c);
    skeletons();
    setTab(S.tab, true);
    update();
  }

  // ---------------------------------------------------------------- 計算と描き直し
  function update() {
    R = Sim.run(M, params());
    updPane(S.tab);
    styleRoutes();
    drawSelection();
    drawMarks();
    updLegend();
    updTools();
  }
  function later() {
    if (pending) return;
    pending = true;
    requestAnimationFrame(() => { pending = false; update(); });
  }
  function updPane(tab) {
    if (tab === "overview") updOverview();
    else if (tab === "route") updRoute();
    else if (tab === "depot") updDepot();
    else updData();
  }
  function setTab(tab, quiet) {
    if (!TABS.includes(tab)) tab = "overview";
    S.tab = tab;
    for (const t of TABS) {
      $("tab-" + t).setAttribute("aria-selected", t === tab ? "true" : "false");
      $("pane-" + t).hidden = t !== tab;
    }
    if (location.hash.replace("#", "") !== tab) { try { history.replaceState(null, "", "#" + tab); } catch (e) { location.hash = tab; } }
    if (!quiet && R) { updPane(tab); styleRoutes(); drawSelection(); drawMarks(); updLegend(); }
    $("panel").scrollTop = 0;
  }
  function setP(k, v) {
    const P = Object.assign({}, S.P);
    if (v === Sim.DEFAULTS[k] || v == null) delete P[k]; else P[k] = v;
    S.P = P;
  }

  // ---------------------------------------------------------------- 地図
  function buildMap(c) {
    if (map) { map.remove(); map = null; }
    map = L.map("map", { preferCanvas: true, zoomSnap: 0.5, minZoom: 9, maxZoom: 18 });
    map.attributionControl.setPrefix(false);
    const bm = c.basemap ? window[c.basemap.global] : null;
    map.attributionControl.addAttribution(`道路${bm ? "と下地" : ""} © <a href="https://www.openstreetmap.org/copyright">OpenStreetMap contributors</a>（ODbL）${bm && /S12/.test(bm.attribution || "") ? "、駅名は国土数値情報（CC BY 4.0）" : ""}`);
    map.createPane("base"); map.getPane("base").style.zIndex = 250;
    map.createPane("hl"); map.getPane("hl").style.zIndex = 450;
    map.createPane("labels"); map.getPane("labels").style.zIndex = 640; map.getPane("labels").style.pointerEvents = "none";
    layers = {
      baseR: L.canvas({ pane: "base", padding: 0.3 }), routeR: L.canvas({ padding: 0.3, tolerance: 6 }), hlR: L.canvas({ pane: "hl", padding: 0.3 }),
      base: L.layerGroup().addTo(map), minor: L.layerGroup(), names: L.layerGroup(), routes: L.layerGroup().addTo(map),
      hl: L.layerGroup().addTo(map), marks: L.layerGroup().addTo(map), poi: L.layerGroup().addTo(map),
      basemap: bm,
    };
    drawBase();
    // 系統の線
    lines = [];
    const box = L.latLngBounds([]);
    D.routes.forEach((rt, r) => routePats(r).forEach((pi) => {
      const pts = patPts(pi);
      if (pts.length < 2) return;
      const ln = L.polyline(pts, { renderer: layers.routeR, weight: 2.5, opacity: 0.9, smoothFactor: 1.2 }).addTo(layers.routes);
      ln.on("click", () => selectRoute(r, true));
      ln.bindTooltip(() => `<b>${esc(rt.name)}</b>　${esc(STATUS[R.routes[r].status].label)}`, { sticky: true });
      lines.push({ r, pi, ln });
      box.extend(ln.getBounds());
    }));
    for (const d of D.depots) box.extend([d.lat, d.lon]);
    layers.box = box.isValid() ? box : L.latLngBounds([[D.center[0] - 0.05, D.center[1] - 0.05], [D.center[0] + 0.05, D.center[1] + 0.05]]);
    map.fitBounds(layers.box, { padding: [20, 20] });
    const zoomed = () => {
      const z = map.getZoom();
      if (z >= 14) layers.minor.addTo(map); else map.removeLayer(layers.minor);
      if (z >= 13) layers.names.addTo(map); else map.removeLayer(layers.names);
    };
    map.on("zoomend", zoomed);
    zoomed();
  }
  /** 下地（OSM から作った線。都市によっては無い）。色は CSS の変数から取るので、明暗が変わったら描き直す。 */
  function drawBase() {
    layers.base.clearLayers(); layers.minor.clearLayers(); layers.names.clearLayers();
    const B = layers.basemap;
    if (!B) return;
    const ll = (c) => c.map(([x, y]) => [y, x]);
    const o = { renderer: layers.baseR, interactive: false };
    const poly = (arr, color) => arr.forEach((c) => L.polygon(ll(c), Object.assign({ stroke: false, fillColor: color, fillOpacity: 1 }, o)).addTo(layers.base));
    const line = (arr, st, to) => arr.forEach((c) => L.polyline(ll(c), Object.assign({ opacity: 1 }, st, o)).addTo(to || layers.base));
    poly(B.park || [], cssVar("--map-park"));
    poly(B.water_area || [], cssVar("--map-water"));
    line(B.water_line || [], { color: cssVar("--map-water"), weight: 1.6 });
    line(B.coast || [], { color: cssVar("--map-water"), weight: 1.4 });
    const W = { 0: 3, 1: 2.4, 2: 1.8, 3: 1.2, 4: 0.7 };
    Object.keys(B.roads || {}).sort().reverse().forEach((k) =>
      line(B.roads[k], { color: cssVar("--map-road-" + k), weight: W[k] || 1 }, k === "4" ? layers.minor : layers.base));
    line(B.rail || [], { color: cssVar("--map-rail"), weight: 2 });
    line(B.rail || [], { color: cssVar("--map-rail-dash"), weight: 0.9, dashArray: "6 6" });
    (B.stations || []).forEach(([x, y, n]) => L.marker([y, x], { pane: "labels", interactive: false,
      icon: L.divIcon({ className: "stlabel", html: esc(n), iconSize: null, iconAnchor: [-6, 6] }) }).addTo(layers.names));
  }
  function styleRoutes() {
    if (!R) return;
    const sel = S.tab === "route" ? S.route : null;
    const col = {};
    for (const k of Object.keys(STATUS)) col[k] = cssVar(STATUS[k].v);
    const order = lines.slice().sort((a, b) => STATUS[R.routes[b.r].status].rank - STATUS[R.routes[a.r].status].rank);
    for (const { r, ln } of order) {
      const st = R.routes[r].status;
      ln.setStyle({ color: col[st], dashArray: st === "road" ? "7 6" : null, weight: st === "none" ? 1.5 : 2.5,
        opacity: sel == null ? 0.9 : r === sel ? 0 : 0.22 });
      ln.bringToFront();
    }
  }
  /** 線の上の位置（始点からの km）で切り出す。 */
  function sliceLine(pts, km0, km1, totalKm) {
    const cum = [0];
    for (let i = 1; i < pts.length; i++) cum.push(cum[i - 1] + map.distance(pts[i - 1], pts[i]) / 1000);
    const f = totalKm > 0 ? cum[cum.length - 1] / totalKm : 1;
    const a = km0 * f, z = km1 * f, out = [];
    const at = (d) => {
      for (let i = 1; i < pts.length; i++) if (d <= cum[i]) {
        const t = (d - cum[i - 1]) / ((cum[i] - cum[i - 1]) || 1);
        return [pts[i - 1][0] + (pts[i][0] - pts[i - 1][0]) * t, pts[i - 1][1] + (pts[i][1] - pts[i - 1][1]) * t];
      }
      return pts[pts.length - 1];
    };
    out.push(at(a));
    for (let i = 0; i < pts.length; i++) if (cum[i] > a && cum[i] < z) out.push(pts[i]);
    out.push(at(z));
    return out;
  }
  function drawFlags(pi, to) {
    const p = D.patterns[pi], rc = R.pat[pi], pts = patPts(pi);
    if (pts.length < 2) return;
    for (const n of rc.narrow) {
      if (n.m < 30) continue;
      L.polyline(sliceLine(pts, n.km, n.km + n.m / 1000, p.km), { renderer: layers.hlR, color: cssVar("--flag"),
        weight: 8, opacity: n.status === "ng" ? 0.9 : 0.45, lineCap: "butt" })
        .bindTooltip(`${n.status === "ng" ? "道幅が基準に足りない" : "道幅の区分だけでは決められない"}　${Math.round(n.m)} m<br>幅 ${n.lo === n.hi ? n.lo.toFixed(1) : n.lo.toFixed(1) + "〜" + (n.hi >= 99 ? "" : n.hi.toFixed(1))} m、${n.oneway ? "一方通行" : "対面通行"}（必要 ${n.need.toFixed(2)} m）`, { sticky: true })
        .addTo(to);
    }
    for (const h of rc.height) {
      L.marker([h.lat, h.lon], { icon: L.divIcon({ className: "mk mk-h", html: `<span class="sq">${h.limit.toFixed(1)}m</span>`, iconSize: null, iconAnchor: [14, 9] }) })
        .bindTooltip(`高さ制限 ${h.limit.toFixed(1)} m${h.name ? "（" + esc(h.name) + "）" : ""}<br>${esc(vehicle().short)} の車高は ${vehicle().height.toFixed(2)} m`).addTo(to);
    }
    for (const w of rc.weight) {
      L.marker([w.lat, w.lon], { icon: L.divIcon({ className: "mk mk-h", html: `<span class="sq">${w.limit}t</span>`, iconSize: null, iconAnchor: [12, 9] }) })
        .bindTooltip(`重さ制限 ${w.limit} t${w.name ? "（" + esc(w.name) + "）" : ""}`).addTo(to);
    }
  }
  /** 選んだ系統を強く描く。道の印（狭い区間、高さ制限）も載せる。 */
  function drawSelection() {
    layers.hl.clearLayers();
    if (!R) return;
    const sel = S.tab === "route" ? S.route : null;
    if (S.show.flags) for (const { r, pi } of lines) if (r !== sel) drawFlags(pi, layers.hl);
    if (sel == null) return;
    const st = R.routes[sel].status;
    const pats = routePats(sel);
    const cur = S.pat != null && pats.includes(S.pat) ? S.pat : null;
    // 白いふちを先に全部描き、その上に線を描く。いま見ている経路は最後に（いちばん上に）描く
    const ordered = pats.filter((pi) => pi !== cur).concat(cur != null ? [cur] : []).filter((pi) => patPts(pi).length > 1);
    for (const pi of ordered) L.polyline(patPts(pi), { renderer: layers.hlR, color: cssVar("--surface"), weight: 8, opacity: 0.95, interactive: false }).addTo(layers.hl);
    for (const pi of ordered) {
      const on = cur == null || pi === cur;
      L.polyline(patPts(pi), { renderer: layers.hlR, color: cssVar(STATUS[st].v), weight: on ? 4.5 : 3, opacity: on ? 1 : 0.55,
        dashArray: st === "road" ? "9 7" : null, interactive: false }).addTo(layers.hl);
    }
    for (const pi of pats) drawFlags(pi, layers.hl);
    const ends = new Set();
    for (const pi of pats) { ends.add(D.patterns[pi].a); ends.add(D.patterns[pi].b); }
    for (const t of ends) {
      const tm = D.terminals[t];
      if (!tm) continue;
      L.marker([tm.lat, tm.lon], { pane: "labels", interactive: false,
        icon: L.divIcon({ className: "mk mk-term", html: `<span class="nm">${esc(tm.name)}</span>`, iconSize: null, iconAnchor: [-8, 8] }) }).addTo(layers.hl);
      L.circleMarker([tm.lat, tm.lon], { renderer: layers.hlR, radius: 5, color: cssVar("--ink"), weight: 2, fillColor: cssVar("--surface"), fillOpacity: 1, interactive: false }).addTo(layers.hl);
    }
  }
  /** 営業所、充電器を置く終点、いまある充電スタンドと変電所。 */
  function drawMarks() {
    layers.marks.clearLayers(); layers.poi.clearLayers();
    if (!R) return;
    D.depots.forEach((d, i) => {
      const on = S.tab === "depot" && S.depot === i;
      L.marker([d.lat, d.lon], { zIndexOffset: 500, keyboard: false,
        icon: L.divIcon({ className: "mk" + (on ? " sel" : ""), html: `<span class="sq">営</span><span class="nm">${esc(d.name.replace(/営業所$/, ""))}</span>`, iconSize: null, iconAnchor: [9, 9] }) })
        .bindTooltip(() => { const x = R.depots[i]; return `<b>${esc(d.name)}</b><br>EV ${x.n} 台、充電口 ${x.chargers}、受電のピーク ${fmt(x.peak)} kW`; })
        .on("click", () => { S.depot = i; setTab("depot"); }).addTo(layers.marks);
    });
    const chosen = new Set(params().terminals || []);
    const cand = new Set(((S.prop && S.prop.sites) || []).map((s) => s.terminal));
    for (const t of new Set([...chosen, ...cand])) {
      const tm = D.terminals[t];
      if (!tm) continue;
      L.marker([tm.lat, tm.lon], { zIndexOffset: 400, keyboard: false,
        icon: L.divIcon({ className: "mk mk-bolt" + (chosen.has(t) ? "" : " cand"), html: `<span class="sq">${BOLT}</span><span class="nm">${esc(tm.name)}</span>`, iconSize: null, iconAnchor: [9, 9] }) })
        .bindTooltip(`${esc(tm.name)}<br>${chosen.has(t) ? "充電器を置く終点" : "充電器の候補（まだ置いていない）"}`).addTo(layers.marks);
    }
    const dot = (p, color, text) => L.circleMarker([p[0], p[1]], { renderer: layers.routeR, radius: 4.5, color: cssVar("--surface"), weight: 1.5, fillColor: color, fillOpacity: 1 })
      .bindTooltip(text).addTo(layers.poi);
    if (S.show.chargers) for (const p of D.pois.chargers || []) dot(p, cssVar("--ink"), `いまある充電スタンド${p[2] ? "<br>" + esc(p[2]) : ""}`);
    if (S.show.subs) for (const p of D.pois.substations || []) dot(p, cssVar("--series-2"), `変電所${p[2] ? "<br>" + esc(p[2]) : ""}${p[3] ? "<br>電圧 " + esc(p[3]) + " V" : ""}`);
  }
  function updLegend() {
    const n = { ok: 0, partly: 0, hard: 0, road: 0, none: 0 };
    R.routes.forEach((x) => { n[x.status]++; });
    const row = (k) => `<div class="row"><span class="ln${k === "road" ? " dash" : ""}" style="border-color:var(${STATUS[k].v})"></span><span class="l">${STATUS[k].label}</span><span class="s">${STATUS[k].short}</span><b>${n[k]}</b></div>`;
    let h = `<div class="ttl">系統の色（${esc(vehicle().short)}、${Sim.SEASONS[R.P.season]}）</div>` + ["ok", "partly", "hard", "road"].map(row).join("");
    if (n.none) h += row("none");
    if (S.show.flags || (S.tab === "route" && S.route != null)) h += `<div class="row opt"><span class="ln" style="border-color:var(--flag);border-top-width:6px"></span>道の印（狭い区間、高さや重さの制限）</div>`;
    if (S.show.chargers) h += `<div class="row opt"><span class="ln" style="border-color:var(--ink);width:8px;border-top-width:8px;border-radius:50%"></span>いまある充電スタンド（OSM）</div>`;
    if (S.show.subs) h += `<div class="row opt"><span class="ln" style="border-color:var(--series-2);width:8px;border-top-width:8px;border-radius:50%"></span>変電所（OSM）</div>`;
    $("legend").innerHTML = h;
  }
  function updTools() {
    const b = (k, label) => `<button type="button" class="chipbtn" data-act="show" data-k="${k}" aria-pressed="${S.show[k] ? "true" : "false"}">${label}</button>`;
    $("maptools").innerHTML = b("flags", "道の印をすべて出す") + b("chargers", "いまある充電スタンド") + b("subs", "変電所") +
      `<button type="button" class="chipbtn" data-act="fit">全体を見る</button>`;
  }
  function selectRoute(r, goTab) {
    S.route = r; S.pat = null; S.block = null; S.allBlocks = false;
    if (goTab) setTab("route", true);
    update();
    const box = L.latLngBounds([]);
    for (const pi of routePats(r)) { const pts = patPts(pi); if (pts.length) box.extend(L.latLngBounds(pts)); }
    if (box.isValid()) map.fitBounds(box, { padding: [40, 40], maxZoom: 15 });
  }

  // ---------------------------------------------------------------- 画面の骨組み（都市を読んだときに 1 回）
  function seg(id, items, attr) {
    return `<div class="seg" id="${id}">${items.map(([v, label, small]) =>
      `<button type="button" data-act="${attr}" data-v="${esc(v)}" aria-pressed="false">${esc(label)}${small ? `<small>${esc(small)}</small>` : ""}</button>`).join("")}</div>`;
  }
  function skeletons() {
    $("pane-overview").innerHTML = `
      <div class="answer">
        <p class="lead" id="ov-lead"></p>
        <div class="bar" id="ov-bar"></div>
        <div class="catlist" id="ov-cats"></div>
        <p class="note" id="ov-note"></p>
      </div>
      <div class="group"><h2>条件を変える</h2>
        <div class="field"><span class="lab">車両</span>${seg("c-vehicle", Sim.VEHICLES.map((v) => [v.id, v.short, `${v.size}・${v.battery_kwh} kWh`]), "vehicle")}</div>
        <div class="field"><span class="lab">季節</span>${seg("c-season", Object.entries(Sim.SEASONS), "season")}</div>
        <div class="field"><span class="lab">電池の状態</span><div class="stack">${seg("c-soh", [["1", "新車"], ["0.9", "90%"], ["0.8", "80%"], ["0.7", "70%"]], "soh")}
          <p class="note">使い込むと入る量が減ります。初めの設定は 90% です。</p></div></div>
        <div class="field"><span class="lab">充電のしかた</span><div class="stack">
          <label class="check" for="c-midday"><input type="checkbox" id="c-midday"><span>昼に営業所へ戻った車は、そのあいだに充電する</span></label>
          <label class="check" for="c-managed"><input type="checkbox" id="c-managed"><span>夜の充電の時間をずらして、受電のピークを下げる</span></label></div></div>
        <div class="field"><label class="lab" for="c-count">EV にする台数</label><div class="stack">
          <input type="range" id="c-count" min="0" max="1" step="1" value="1"><p class="note" id="c-count-out"></p></div></div>
      </div>
      <div class="group"><h2>EV にしたときの数字</h2><div class="tiles" id="ov-tiles"></div></div>
      <div class="group"><h2>1 年の燃料と電気の費用</h2><div id="ov-cost"></div></div>
      <div class="group"><h2>系統ごとの見込み</h2>${seg("c-sort", [["hard", "むずかしい順"], ["name", "番号順"], ["trips", "便の多い順"]], "sort")}
        <div class="tablewrap" id="ov-routes"></div></div>`;
    $("pane-route").innerHTML = `
      <div class="group">
        <label class="lab" for="route-q"><b>系統をさがす</b></label>
        <input type="search" id="route-q" placeholder="番号、行先、停留所の名前" autocomplete="off">
        <div class="chips scroll" id="route-chips"></div>
      </div>
      <div id="route-detail" class="pane" style="padding:0"></div>`;
    $("pane-depot").innerHTML = `
      <div class="group"><h2>営業所ごとの充電</h2><p class="note" id="dp-lead"></p><div class="tablewrap" id="dp-table"></div></div>
      <div class="group" id="dp-detail"></div>
      <div class="group"><h2>折り返し場に充電器を置く</h2><div id="dp-term" class="group"></div></div>`;
    $("pane-data").innerHTML = `
      <div class="group"><h2>車両</h2><div class="vcards" id="da-vehicles"></div></div>
      <div class="group"><h2>前提の数字</h2><p class="note">数字を書き換えると、すぐに計算し直します。出どころのない数字は、このアプリの見込みです。</p>
        <div class="form" id="da-form"></div>
        <label class="check" for="f-width_block"><input type="checkbox" id="f-width_block"><span>道幅が基準に足りない区間（合計 100 m 以上）のある経路は、通れないものとして数える</span></label>
        <button type="button" class="btn ghost" data-act="reset">初めの設定に戻す</button></div>
      <div class="group"><h2>公表されている数字との突き合わせ</h2><div class="tablewrap" id="da-check"></div></div>
      <div class="group"><h2>計算のしかたと限界</h2><ul class="plain" id="da-method"></ul></div>
      <div class="group"><h2>データと出典</h2><div id="da-sources" class="group"></div></div>`;
    $("route-q").value = S.q;
    buildForm();
  }

  // ---------------------------------------------------------------- 全体
  function press(id, value) {
    for (const b of $(id).querySelectorAll("button")) b.setAttribute("aria-pressed", b.dataset.v === String(value) ? "true" : "false");
  }
  function updOverview() {
    const P = R.P, V = R.V, c = R.count, t = R.totals;
    const okN = c.A + c.B + c.C;
    $("ov-lead").innerHTML = `平日に動く車 <b class="num">${fmt(R.n)}</b> 台のうち <span class="big">${fmt(okN)}</span> 台（${pct(R.n ? okN / R.n : 0)}）は、${esc(V.short)} に置き換えられます。`;
    $("ov-bar").innerHTML = CATS.filter((k) => c[k] > 0).map((k) =>
      `<span class="cat-${k} seg-${k}" style="flex:${c[k]}" data-tip="${esc(CAT[k])}　${fmt(c[k])} 台（${pct(c[k] / R.n)}）">${c[k] / R.n >= 0.08 ? fmt(c[k]) : ""}</span>`).join("");
    $("ov-bar").setAttribute("role", "img");
    $("ov-bar").setAttribute("aria-label", CATS.map((k) => `${CAT[k]} ${c[k]} 台`).join("、"));
    $("ov-cats").innerHTML = CATS.map((k) =>
      `<span class="cat cat-${k}">${k}</span><span>${CAT[k]}</span><span class="n">${fmt(c[k])}</span><span class="p">${pct(R.n ? c[k] / R.n : 0)}</span>`).join("");
    const notes = ["車 1 台の 1 日の動きは、時刻表から組み立てた見積もりです（事業者の実際の運用とは違います）。"];
    if (c.D > 0) notes.push(`電池が足りない ${fmt(c.D)} 台を、途中で充電済みの車と取り替えて走らせるなら、車を ${fmt(R.extra)} 台ほど足す計算になります（多めの見積もり）。`);
    if (c.C === 0 && c.D > 0 && !(P.terminals || []).length) notes.push("折り返し場に充電器を置く案は「営業所と充電」の画面で試せます。");
    $("ov-note").textContent = notes.join("");

    press("c-vehicle", P.vehicle); press("c-season", P.season); press("c-soh", P.soh); press("c-sort", S.sort);
    $("c-midday").checked = !!P.midday; $("c-managed").checked = !!P.managed;
    const sl = $("c-count");
    sl.max = Math.max(R.eligible, 1);
    const n = (P.scope && P.scope.n != null) ? Math.min(P.scope.n, R.eligible) : R.eligible;
    if (document.activeElement !== sl) sl.value = n;
    $("c-count-out").textContent = (P.scope && P.scope.n != null)
      ? `${fmt(R.nEv)} 台（置き換えられる ${fmt(R.eligible)} 台のうち、1 日に走る距離の長い車から）`
      : `${fmt(R.nEv)} 台（置き換えられる車をすべて）。つまみを左へ動かすと台数を絞れます。`;

    const s = t.seasonKwhPerKm;
    const tile = (k, v, sub) => `<div class="tile"><span class="k">${k}</span><span class="v">${v}</span><span class="s">${sub}</span></div>`;
    const un = R.depots.reduce((a, d) => a + d.unmanaged.peak, 0);
    $("ov-tiles").innerHTML = [
      tile("EV にする車", `${fmt(t.n)}<small>台</small>`, `走る距離では全体の ${pct(t.kmShare)}`),
      tile("営業所の充電口", `${fmt(t.depotChargers)}<small>口</small>`, `折り返し場の充電器 ${(P.terminals || []).length} か所`),
      tile("受電のピーク（営業所の合計）", `${fmt(t.peakKw)}<small>kW</small>`, P.managed ? `時間をずらさないと ${fmt(un)} kW` : `時間をずらすと ${fmt(R.depots.reduce((a, d) => a + d.managed.peak, 0))} kW`),
      tile("1 年に使う電気", `${fmt(t.kwhGrid / 1000)}<small>MWh</small>`, `電費は年平均 ${fmt(t.kwhPerKm, 2)} kWh/km（春秋 ${fmt(s.mild, 1)}、夏 ${fmt(s.summer, 1)}、冬 ${fmt(s.winter, 1)}）`),
      tile("燃料と電気の差（1 年）", yenHtml(t.saving, true), t.saving >= 0 ? "軽油代より電気代のほうが安い" : "電気代（基本料金を含む）のほうが高い"),
      tile("初めにかかる費用（補助のあと）", yenHtml(t.capex), `車両の差額 ${yen(t.vehicleExtra)} − 補助 ${yen(t.vehicleSubsidy)}、充電器 ${yen(t.chargerYen - t.chargerSubsidy)}`),
      tile("CO2", `${t.co2Cut >= 0 ? "−" : "+"}${fmt(Math.abs(t.co2Cut))}<small>t/年</small>`, `ディーゼル ${fmt(t.co2Diesel)} t → EV ${fmt(t.co2Ev)} t（${pct(Math.abs(t.co2CutShare))} ${t.co2Cut >= 0 ? "減" : "増"}）`),
      tile("費用を取り戻すまで", Number.isFinite(t.payback) ? `${fmt(t.payback, t.payback < 10 ? 1 : 0)}<small>年</small>` : "取り戻せない",
        `${P.years} 年の合計で ${yen(t.lifetime, true)}（電池の交換は含まない）`),
    ].join("");

    // 費用の内訳（横棒 2 本）。ディーゼルは軽油代、EV は電力量料金 + 基本料金
    const mx = Math.max(t.fuelYen, t.energyYen + t.demandYen, 1);
    const sp = (v, color, tip) => `<span style="width:${(v / mx * 100).toFixed(2)}%;background:${color}" data-tip="${esc(tip)}"></span>`;
    $("ov-cost").innerHTML = t.n === 0 ? `<p class="note">EV にする車が 0 台です。</p>` : `
      <div class="cost" role="img" aria-label="1 年の費用。ディーゼル 軽油代 ${yen(t.fuelYen)}、EV 電力量料金 ${yen(t.energyYen)} と基本料金 ${yen(t.demandYen)}">
        <span>ディーゼル</span><div class="track">${sp(t.fuelYen, "var(--ink-3)", `軽油代 ${yen(t.fuelYen)}（${fmt(t.litres / 1000)} kL）`)}</div><span class="amt">${yen(t.fuelYen)}</span>
        <span>EV</span><div class="track">${sp(t.energyYen, "var(--series-1)", `電力量料金 ${yen(t.energyYen)}（${fmt(t.kwhGrid / 1000)} MWh）`)}${sp(t.demandYen, "var(--series-2)", `基本料金 ${yen(t.demandYen)}（ピーク ${fmt(t.peakKw)} kW）`)}</div><span class="amt">${yen(t.energyYen + t.demandYen)}</span>
      </div>
      <div class="keyline"><span><i style="background:var(--ink-3)"></i>軽油代</span><span><i style="background:var(--series-1)"></i>電力量料金 ${yen(t.energyYen)}</span><span><i style="background:var(--series-2)"></i>基本料金 ${yen(t.demandYen)}</span></div>
      <p class="note">1 km あたりでは、ディーゼル ${fmt(t.yenPerKmDiesel, 1)} 円、EV ${fmt(t.yenPerKmEv, 1)} 円。基本料金は受電のピークで決まるので、夜の充電の時間をずらすかどうかで変わります。${t.maintYen ? `整備費の差 ${yen(t.maintYen)} も見込んでいます。` : ""}</p>`;
    updRouteTable();
  }
  function shareBar(x) {
    return `<div class="share"><div class="mini">${CATS.map((k) => (x.share[k] > 0 ? `<span style="flex:${x.share[k].toFixed(4)};background:${k === "R" ? "var(--cat-r)" : `var(${CAT_VAR[k]})`}"></span>` : "")).join("")}</div><b>${pct(x.okShare)}</b></div>`;
  }
  function updRouteTable() {
    const rows = D.routes.map((rt, r) => ({ r, rt, x: R.routes[r] }));
    const byName = (a, b) => a.rt.name.localeCompare(b.rt.name, "ja", { numeric: true });
    if (S.sort === "name") rows.sort(byName);
    else if (S.sort === "trips") rows.sort((a, b) => b.rt.trips[0] - a.rt.trips[0] || byName(a, b));
    else rows.sort((a, b) => STATUS[a.x.status].rank - STATUS[b.x.status].rank || a.x.okShare - b.x.okShare || byName(a, b));
    $("ov-routes").innerHTML = `<table class="tbl"><thead><tr><th>系統</th><th>見込み</th><th>置き換えられる割合</th><th class="r">平日の便</th><th>営業所</th></tr></thead><tbody>${
      rows.map(({ r, rt, x }) => `<tr class="pick" data-act="route" data-r="${r}"><td><button type="button" class="rowbtn" aria-label="${esc(rt.name)} 系統を開く"><span class="badge">${esc(rt.name)}</span></button></td>
        <td><span class="status st-${x.status}"><i></i>${STATUS[x.status].label}</span></td>
        <td>${x.status === "none" ? "―" : shareBar(x)}</td><td class="r">${fmt(rt.trips[0])}</td><td>${esc((D.depots[rt.depot] || {}).name || "―").replace(/営業所$/, "")}</td></tr>`).join("")}</tbody></table>`;
  }

  // ---------------------------------------------------------------- 系統
  function routeMatches(r, q) {
    if (!q) return true;
    const rt = D.routes[r];
    const hay = [rt.name, rt.long, ...rt.pat.map((pi) => D.patterns[pi].h), ...rt.pat.flatMap((pi) => [termName(D.patterns[pi].a), termName(D.patterns[pi].b)])].join(" ");
    return hay.toLowerCase().includes(q.toLowerCase());
  }
  function updRoute() {
    const q = S.q.trim();
    const idx = D.routes.map((_, r) => r).filter((r) => routeMatches(r, q))
      .sort((a, b) => D.routes[a].name.localeCompare(D.routes[b].name, "ja", { numeric: true }));
    let hit = idx;
    if (q && !idx.length) {
      // 停留所の名前でもさがす
      const ql = q.toLowerCase();
      hit = D.routes.map((_, r) => r).filter((r) => D.routes[r].pat.some((pi) => (D.patterns[pi].st || []).some((si) => String((D.stops[si] || [])[2] || "").toLowerCase().includes(ql))));
    }
    $("route-chips").innerHTML = hit.length ? hit.map((r) =>
      `<button type="button" class="chipbtn" data-act="route" data-r="${r}" aria-pressed="${r === S.route ? "true" : "false"}" title="${esc(D.routes[r].long || "")}">${esc(D.routes[r].name)}</button>`).join("")
      : `<p class="note">「${esc(q)}」に合う系統はありません。番号か行先の一部を入れてください。</p>`;
    const el = $("route-detail");
    if (S.route == null) {
      el.innerHTML = `<p class="note">系統を選ぶと、道の条件、坂、車ごとの電池残量、この系統だけを EV にしたときの数字が出ます。地図の線を押しても選べます。</p>`;
      return;
    }
    routeDetail(el, S.route);
  }
  function routeDetail(el, r) {
    const rt = D.routes[r], x = R.routes[r], V = R.V, P = R.P;
    const pats = routePats(r);
    const blocks = M.routeBlocks[r].map(([bi]) => R.blocks[bi]);
    const cn = { A: 0, B: 0, C: 0, D: 0, R: 0 };
    blocks.forEach((b) => { cn[b.cat]++; });
    const okN = cn.A + cn.B + cn.C;
    let main;
    if (x.status === "none") main = "平日は走らない系統です。";
    else if (x.status === "road") main = `${esc(V.short)} では通れない道があります。`;
    else if (x.status === "ok") main = `この系統を走る車 ${blocks.length} 台は、すべて ${esc(V.short)} に置き換えられます。`;
    else main = `この系統を走る車 ${blocks.length} 台のうち、置き換えられるのは ${okN} 台です。${cn.D} 台は電池が足りません。`;
    const detail = [];
    if (cn.B) detail.push(`${cn.B} 台は、昼に営業所で充電すれば足ります。`);
    if (cn.C) detail.push(`${cn.C} 台は、折り返し場の充電器で足ります。`);
    if (cn.R && x.status !== "road") detail.push(`${cn.R} 台は、通れない道のある経路を走ります。`);
    for (const s of x.reasons) detail.push(esc(s));
    const off = rt.official;
    const fact = (k, v, u) => `<div><span class="k">${k}</span><span class="v">${v}${u ? `<small>${u}</small>` : ""}</span></div>`;
    let h = `
      <div class="rhead"><span class="badge">${esc(rt.name)}</span><h2>${esc(rt.long && rt.long.replace(/系統$/, "") !== rt.name ? rt.long : [...new Set(pats.flatMap((pi) => [termName(D.patterns[pi].a), termName(D.patterns[pi].b)]))].slice(0, 3).join(" ・ "))}</h2></div>
      <div class="verdict v-${x.status}"><p class="main"><span class="status st-${x.status}"><i></i></span>${main}</p>${detail.length ? `<ul>${detail.map((s) => `<li>${s}</li>`).join("")}</ul>` : ""}</div>
      <div class="facts">
        ${fact("平日の便", fmt(rt.trips[0]), "便")}${fact("土曜・休日", `${fmt(rt.trips[1])}・${fmt(rt.trips[2])}`, "便")}
        ${fact("平日に走る距離", fmt(rt.km[0]), "km")}${fact("営業所", esc(((D.depots[rt.depot] || {}).name || "―").replace(/営業所$/, "")), "")}
        ${off && off.riders_day != null ? fact("乗る人（公表値）", fmt(off.riders_day), "人/日") : ""}${off && off.coeff != null ? fact("営業係数（公表値）", fmt(off.coeff, 1), "") : ""}
      </div>`;

    // 道の条件
    // 行きと帰りで同じ場所を 2 回拾うので、場所を 100 m ほどに丸めてまとめる
    const flags = [];
    const near = (lat, lon) => `${lat.toFixed(3)},${lon.toFixed(3)}`;
    let widthKm = 0, km = 0, motor = 0;
    for (const pi of pats) {
      const p = D.patterns[pi], rc = R.pat[pi], pts = patPts(pi);
      km += p.km; widthKm += Math.max(p.km * (p.m ?? 1) - (p.uk || 0), 0);
      motor = Math.max(motor, rc.motorKm);
      for (const hgt of rc.height) flags.push({ key: `h${hgt.limit}:${near(hgt.lat, hgt.lon)}`, hard: true, sort: 0, lat: hgt.lat, lon: hgt.lon,
        text: `高さ制限 ${hgt.limit.toFixed(1)} m${hgt.name ? "（" + esc(hgt.name) + "）" : ""}。${esc(V.short)} の車高は ${V.height.toFixed(2)} m` });
      for (const w of rc.weight) flags.push({ key: `w${w.limit}:${near(w.lat, w.lon)}`, hard: true, sort: 0, lat: w.lat, lon: w.lon, text: `重さ制限 ${w.limit} t。車両総重量は ${V.gvw_t} t` });
      for (const n of rc.narrow) {
        if (n.m < 30) continue;
        const mid = pts.length > 1 ? sliceLine(pts, n.km + n.m / 2000, n.km + n.m / 2000, p.km)[0] : [n.lat, n.lon];
        const w = n.lo === n.hi ? `${n.lo.toFixed(1)} m` : `${n.lo.toFixed(1)}〜${n.hi >= 99 ? "" : n.hi.toFixed(1)} m`;
        flags.push({ key: `n${n.status}:${near(mid[0], mid[1])}`, hard: false, sort: n.status === "ng" ? 2 : 3, m: n.m, lat: mid[0], lon: mid[1],
          text: `${n.status === "ng" ? "道幅が基準に足りない" : "道幅の区分だけでは決められない"}区間 ${Math.round(n.m)} m（幅 ${w}、${n.oneway ? "一方通行" : "対面通行"}。${V.width.toFixed(2)} m 幅の車に要るのは ${n.need.toFixed(2)} m）` });
      }
    }
    if (motor > 0.05) flags.push({ key: "m", hard: true, sort: 1, text: `制限速度が 60 km/h を超える自動車専用道を ${motor.toFixed(1)} km 走る` });
    const seen = new Set();
    const uniq = flags.filter((f) => !seen.has(f.key) && seen.add(f.key)).sort((a, b) => a.sort - b.sort || (b.m || 0) - (a.m || 0));
    const show = uniq.slice(0, 8);
    h += `<div class="group"><h2>道の条件</h2>${show.length ? `<ul class="flaglist">${show.map((f) =>
      `<li><span class="tag${f.hard ? " hard" : ""}">${f.hard ? "通れない" : "要確認"}</span><span>${f.text}${f.lat != null ? `<button type="button" class="linkbtn" data-act="zoom" data-lat="${f.lat}" data-lon="${f.lon}">地図で見る</button>` : ""}</span></li>`).join("")}</ul>`
      : `<p>高さ制限、重さ制限、自動車専用道、狭い区間は見つかりませんでした。</p>`}
      ${uniq.length > show.length ? `<p class="note">ほかに ${uniq.length - show.length} か所あります（地図に出ています）。</p>` : ""}
      <p class="note">${esc(V.short)} の幅はディーゼルの大型車と同じ ${V.width.toFixed(2)} m なので、いま大型車で走っている系統はそのまま通れます。道幅の印は、いま中型や小型の車で走っている系統を見つけるためのものです。経路のうち OSM に道幅の手がかり（幅、幅の区分、車線の数）がある区間は ${pct(km ? widthKm / km : 0)} です。</p></div>`;

    // 経路と坂
    if (S.pat == null || !pats.includes(S.pat)) S.pat = pats.slice().sort((a, b) => D.patterns[b].n[0] - D.patterns[a].n[0])[0];
    const p = D.patterns[S.pat];
    const one = Sim.legEnergy([Sim.TRIP, 0, p.run, p.km, S.pat, p.a, p.b], M, V, P);
    h += `<div class="group"><h2>経路と坂</h2>
      <div class="chips">${pats.map((pi) => `<button type="button" class="chipbtn" style="font:inherit;text-align:left" data-act="pat" data-p="${pi}" aria-pressed="${pi === S.pat ? "true" : "false"}">${esc(termName(D.patterns[pi].a))} → ${esc(D.patterns[pi].h || termName(D.patterns[pi].b))}<small style="display:block;font-size:11px;opacity:.8">${D.patterns[pi].km.toFixed(1)} km・平日 ${D.patterns[pi].n[0]} 便</small></button>`).join("")}</div>
      <div id="ch-prof"></div>
      <div class="facts">${fact("上りの合計", fmt(p.up), "m")}${fact("下りの合計", fmt(p.dn), "m")}${fact("いちばん急な坂", fmt(p.gr, 1), "%")}
        ${fact("かかる時間", fmt(p.run), "分")}${fact("平均の速さ", fmt(p.run > 0 ? p.km / (p.run / 60) : 0, 1), "km/h")}${fact("1 便の電力量", fmt(one, 1), `kWh（${fmt(p.km > 0 ? one / p.km : 0, 2)} kWh/km）`)}</div>
      <p class="note">標高は国土地理院の標高タイルから。橋とトンネルは前後の高さでならしています。速さが遅い経路ほど、空調と補機の分だけ 1 km あたりの電力量が増えます。</p></div>`;

    // 車ごとの 1 日
    const sorted = blocks.slice().sort((a, b) => a.minSoc - b.minSoc);
    if (S.block == null || !sorted.some((b) => b.i === S.block)) S.block = sorted.length ? sorted[0].i : null;
    const list = S.allBlocks ? sorted : sorted.slice(0, 6);
    h += `<div class="group"><h2>この系統を走る車の 1 日（${blocks.length} 台）</h2>
      ${blocks.length ? `<div class="blocklist">${list.map((b) => blockRow(b)).join("")}</div>` : `<p class="note">平日にこの系統を走る車はありません。</p>`}
      ${sorted.length > 6 ? `<button type="button" class="linkbtn" data-act="allblocks">${S.allBlocks ? "少なく表示する" : `残りの ${sorted.length - 6} 台も表示する`}</button>` : ""}
      <div id="ch-soc"></div></div>`;

    // この系統だけ EV にすると
    const sc = Sim.run(M, Object.assign({}, params(), { scope: { route: r } }));
    const t = sc.totals;
    h += `<div class="group"><h2>この系統を走る車だけを EV にすると</h2>${t.n ? `
      <div class="facts">${fact("EV にする車", fmt(t.n), "台")}${fact("充電口", fmt(t.depotChargers), "口")}${fact("受電のピーク", fmt(t.peakKw), "kW")}
        ${fact("1 年の電気", fmt(t.kwhGrid / 1000), "MWh")}${fact("燃料と電気の差", yenParts(t.saving, true)[0], yenParts(t.saving, true)[1] + "/年")}${fact("初めの費用", yenParts(t.capex)[0], yenParts(t.capex)[1])}
        ${fact("CO2", (t.co2Cut >= 0 ? "−" : "+") + fmt(Math.abs(t.co2Cut)), "t/年")}</div>
      <p class="note">ほかの系統も続けて走る車を含みます。費用は「前提とデータ」の数字で計算しています。</p>` : `<p class="note">置き換えられる車がありません。</p>`}</div>`;
    el.innerHTML = h;
    profChart(S.pat);
    if (S.block != null) socChart(S.block);
  }
  function blockRow(b) {
    const blk = M.blocks[b.i];
    const t0 = Math.floor(blk.start / 60) * 60, t1 = Math.ceil(blk.end / 60) * 60;
    const lo = Math.min(0, b.minSoc);
    return `<button type="button" class="blockrow" data-act="block" data-b="${b.i}" aria-pressed="${b.i === S.block ? "true" : "false"}">
      <span class="cat cat-${b.cat}">${b.cat}</span>
      <span class="meta">出庫 ${hm(blk.start)} → 入庫 ${hm(blk.end)}、${fmt(b.km)} km<br>いちばん減ったとき <b>${pct(b.minSoc)}</b></span>
      ${Ch.spark(b.sim.trace.map(([t, v]) => [t, v]), { xMin: t0, xMax: t1, yMin: lo, yMax: 1, ref: R.P.reserve, color: `var(${CAT_VAR[b.cat]})`, width: 110, height: 30 })}</button>`;
  }
  function legText(lg) {
    if (lg[0] === Sim.TRIP) { const p = D.patterns[lg[4]]; return `${routeName(p.r)} 系統 ${p.h || termName(p.b)} 行き`; }
    if (lg[0] === Sim.DEADHEAD) return `回送（${termName(lg[5])} → ${termName(lg[6])}）`;
    if (lg[0] === Sim.PULL_OUT) return `出庫（営業所 → ${termName(lg[6])}）`;
    return `入庫（${termName(lg[5])} → 営業所）`;
  }
  function socChart(bi) {
    const el = $("ch-soc");
    if (!el) return;
    const blk = M.blocks[bi], b = R.blocks[bi], sim = b.sim;
    const x0 = Math.floor(blk.start / 60) * 60, x1 = Math.max(Math.ceil(blk.end / 60) * 60, x0 + 60);
    const span = (x1 - x0) / 60, stepH = span > 16 ? 3 : span > 8 ? 2 : 1;
    const xT = [];
    for (let hr = Math.ceil(x0 / 60 / stepH) * stepH; hr * 60 <= x1; hr += stepH) xT.push({ v: hr * 60, label: `${hr}時` });
    const lo = Math.min(0, Math.floor(b.minSoc * 5) / 5);
    const yT = [];
    for (let v = lo; v <= 1.0001; v += 0.2) yT.push({ v: +v.toFixed(2), label: `${Math.round(v * 100)}%` });
    const what = (t) => {
      const legs = blk.legs;
      for (let k = 0; k < legs.length; k++) {
        const lg = legs[k];
        if (t < lg[1]) return k === 0 ? "出庫の前" : legs[k - 1][0] === Sim.PULL_IN ? "営業所にいる" : `${termName(lg[5])} で待つ`;
        if (t <= lg[2]) return legText(lg);
      }
      return "入庫のあと";
    };
    const pts = sim.trace.map(([t, v]) => [t, v]);
    const refs = [{ y: R.P.reserve, label: `残しておく残量 ${Math.round(R.P.reserve * 100)}%` }];
    if (lo < 0) refs.push({ y: 0, label: "電池が空" });
    Ch.line(el, {
      label: `電池残量の動き。出庫 ${hm(blk.start)}、入庫 ${hm(blk.end)}、いちばん減ったとき ${pct(b.minSoc)}`, height: 210,
      series: [{ name: "電池残量", color: `var(${CAT_VAR[b.cat]})`, pts, area: lo >= 0, endDot: true }],
      xMin: x0, xMax: x1, xTicks: xT, yMin: lo, yMax: 1, yTicks: yT, refs,
      bands: [...sim.mid.map(([a, z]) => ({ x0: a, x1: z })), ...sim.term.map(([, a, z]) => ({ x0: a, x1: z }))],
      tip: (t) => { const v = Ch.valueAt(pts, t); return `<b>${hm(t)}</b>　残量 <b>${pct(v)}</b>（${fmt(v * sim.cap)} kWh）<br>${esc(what(t))}`; },
      table: { head: ["時刻", "内容", "距離", "終わりの残量"], rows: blk.legs.map((lg) => [`${hm(lg[1])}〜${hm(lg[2])}`, legText(lg), `${lg[3].toFixed(1)} km`, pct(Ch.valueAt(pts, lg[2]))]) },
      tableOpen: !!S.tbl.soc, onTable: (o) => { S.tbl.soc = o; },
    });
    el.insertAdjacentHTML("beforeend", `<p class="note">選んだ車: <span class="cat cat-${b.cat}">${b.cat}</span> ${CAT[b.cat]}。1 日に ${fmt(b.km)} km 走り、${fmt(b.used)} kWh 使う（${fmt(b.km > 0 ? b.used / b.km : 0, 2)} kWh/km）。${sim.mid.length || sim.term.length ? "うすい帯は充電している時間です。" : ""}夜に入れ直す量は ${fmt(b.need)} kWh。</p>`);
  }
  function profChart(pi) {
    const el = $("ch-prof");
    if (!el) return;
    const p = D.patterns[pi];
    const prof = p.prof || [];
    if (prof.length < 2) { el.innerHTML = `<p class="note">この経路の標高のデータはありません。</p>`; return; }
    const pts = prof.map((z, i) => [Math.min(i * 0.1, p.km), z]);
    pts[pts.length - 1][0] = p.km;
    let lo = Math.min(...prof), hi = Math.max(...prof);
    const step = Math.max(hi - lo, 20) <= 40 ? 10 : (hi - lo) <= 100 ? 20 : 50;
    lo = Math.floor(lo / step) * step; hi = Math.max(Math.ceil(hi / step) * step, lo + 2 * step);
    const yT = [];
    for (let v = lo; v <= hi + 1e-6; v += step) yT.push({ v, label: `${v} m` });
    const xs = Ch.ticks(0, p.km, 6).filter((v) => v <= p.km + 1e-6);
    const rows = [];
    for (let d = 0; d <= p.km + 1e-6; d += Math.max(0.5, Math.round(p.km / 12 / 0.5) * 0.5)) rows.push([`${d.toFixed(1)} km`, `${fmt(Ch.valueAt(pts, d))} m`]);
    Ch.line(el, {
      label: `標高の断面。${termName(p.a)} から ${termName(p.b)} まで ${p.km.toFixed(1)} km、上り ${p.up} m、下り ${p.dn} m`, height: 160,
      series: [{ name: "標高", color: "var(--series-1)", pts, area: true }],
      xMin: 0, xMax: p.km, xTicks: xs.map((v) => ({ v, label: `${+v.toFixed(1)} km` })), yMin: lo, yMax: hi, yTicks: yT,
      tip: (d) => `<b>${d.toFixed(1)} km</b>　標高 <b>${fmt(Ch.valueAt(pts, d))} m</b>`,
      table: { head: ["始点から", "標高"], rows }, tableOpen: !!S.tbl.prof, onTable: (o) => { S.tbl.prof = o; },
    });
  }

  // ---------------------------------------------------------------- 営業所と充電
  function updDepot() {
    const P = R.P, V = R.V;
    const kw = Math.min(P.depot_kw, V.charge_kw);
    $("dp-lead").textContent = `充電器は 1 口 ${fmt(kw)} kW${P.depot_kw > V.charge_kw ? `（${V.short} が受けられる上限）` : ""}、その日に使った分を翌朝の出庫までに入れ直す計算です。`;
    $("dp-table").innerHTML = `<table class="tbl"><thead><tr><th>営業所</th><th class="r">EV の車</th><th class="r">充電口</th><th class="r">ピーク（ずらす）</th><th class="r">ずらさない</th><th>受電</th></tr></thead><tbody>${
      R.depots.map((d, i) => `<tr class="pick" data-act="depot" data-d="${i}" aria-selected="${i === S.depot ? "true" : "false"}">
        <td><button type="button" class="rowbtn">${esc(D.depots[i].name.replace(/営業所$/, ""))}</button></td><td class="r">${fmt(d.n)}</td><td class="r">${fmt(d.chargers)}</td>
        <td class="r">${fmt(d.managed.peak)} kW</td><td class="r">${fmt(d.unmanaged.peak)} kW</td><td>${d.n ? d.level : "―"}</td></tr>`).join("")}</tbody></table>`;
    const d = R.depots[S.depot], dep = D.depots[S.depot];
    const el = $("dp-detail");
    if (!d.n) {
      el.innerHTML = `<h2>${esc(dep.name)}</h2><p class="note">この営業所には、いまの条件で EV にする車がありません。</p>`;
    } else {
      const eff = P.charge_eff;
      const inUse = (k) => Math.ceil((P.managed ? d.managed.curve : d.unmanaged.curve)[k] * eff / kw - 1e-6);
      let dayMax = 0;
      for (let k = 60; k < 96; k++) dayMax = Math.max(dayMax, inUse(k));          // 10 時〜16 時
      const big = d.unmanaged.peak >= 2000 || d.managed.peak >= 2000;
      el.innerHTML = `<h2>${esc(dep.name)}　EV ${fmt(d.n)} 台</h2>
        <p>着いた車から順に充電を始めると、受電のピークは <b class="num">${fmt(d.unmanaged.peak)}</b> kW。時間をずらすと <b class="num">${fmt(d.managed.peak)}</b> kW で足ります（同時に充電するのは最大 ${fmt(d.managed.concurrent)} 台）。</p>
        ${big ? `<p>契約電力が 2,000 kW 以上になると、受電は特別高圧になります。${d.managed.peak < 2000 ? "時間をずらせば高圧のままで足ります。" : "時間をずらしても 2,000 kW を超えるので、営業所を分けるか台数を絞る検討が要ります。"}</p>` : ""}
        <div id="ch-load"></div>
        <div class="facts">
          <div><span class="k">夜に入れる電気（受電側）</span><span class="v">${fmt((d.nightKwh) / eff)}<small>kWh</small></span></div>
          <div><span class="k">昼に入れる電気</span><span class="v">${fmt(d.midKwh / eff)}<small>kWh</small></span></div>
          <div><span class="k">充電口</span><span class="v">${fmt(d.chargers)}<small>口</small></span></div>
          <div><span class="k">10〜16 時に空く充電口</span><span class="v">${fmt(Math.max(d.chargers - dayMax, 0))}<small>口</small></span></div>
        </div>
        ${d.short ? `<p><span class="status st-hard"><i></i></span>${fmt(d.short)} 台は、翌朝の出庫までに充電が終わりません。充電器の出力か、車の入れ替えの見直しが要ります。</p>` : ""}
        <p class="note">昼に空く充電口は、一般の EV に開放できるかを考えるときの目安です。受電の区分は、この充電の分だけで見ています（営業所の建物で使う電気は含みません）。</p>`;
      loadChart(d);
    }
    updTerminals();
  }
  function loadChart(d) {
    const el = $("ch-load");
    if (!el) return;
    const n = d.curve.length, half = n / 2;                // 正午から翌日の正午まで並べる
    const rot = (curve) => { const pts = []; for (let k = 0; k <= n; k++) pts.push([12 + k * 24 / n, curve[(Math.min(k, n - 1) + half) % n]]); return pts; };
    const un = rot(d.unmanaged.curve), mg = rot(d.managed.curve);
    const at = (pts) => (x) => pts[Math.min(Math.max(Math.floor((x - 12) * n / 24), 0), n - 1)][1];
    const top = Math.max(d.unmanaged.peak, d.managed.peak, 10);
    const yts = Ch.ticks(0, top * 1.08, 4);
    const yMax = Math.max(yts[yts.length - 1], top * 1.08);
    const refs = yMax >= 1500 ? [{ y: 2000, label: "特別高圧の境 2,000 kW" }] : [];
    const rows = [];
    for (let hr = 12; hr < 36; hr++) {
      const mx = (pts) => Math.max(...pts.slice((hr - 12) * n / 24, (hr - 11) * n / 24).map((p) => p[1]));
      rows.push([`${hr % 24} 時台`, `${fmt(mx(un))} kW`, `${fmt(mx(mg))} kW`]);
    }
    Ch.line(el, {
      label: `営業所の充電の負荷。着いた順に充電するとピーク ${fmt(d.unmanaged.peak)} kW、時間をずらすと ${fmt(d.managed.peak)} kW`, height: 220, padL: 58,
      series: [{ name: "着いた順に充電する", color: "var(--series-2)", pts: un, step: true, at: at(un) },
        { name: "時間をずらす", color: "var(--series-1)", pts: mg, step: true, area: true, at: at(mg) }],
      xMin: 12, xMax: 36, xTicks: [12, 15, 18, 21, 24, 27, 30, 33, 36].map((v) => ({ v, label: `${v % 24}時` })),
      yMin: 0, yMax, yTicks: yts.map((v, i) => ({ v, label: i === yts.length - 1 ? `${fmt(v)} kW` : fmt(v) })), refs,
      tip: (x) => `<b>${hm((x % 24) * 60)}</b><div class="row"><i style="background:var(--series-2)"></i>着いた順 <b>${fmt(at(un)(x))} kW</b></div><div class="row"><i style="background:var(--series-1)"></i>ずらす <b>${fmt(at(mg)(x))} kW</b></div>`,
      table: { head: ["時刻", "着いた順に充電する", "時間をずらす"], rows }, tableOpen: !!S.tbl.load, onTable: (o) => { S.tbl.load = o; },
    });
    el.insertAdjacentHTML("beforeend", `<p class="note">縦は受電の電力（kW）、横は正午から翌日の正午まで。</p>`);
  }
  const propKey = () => JSON.stringify(Object.assign({}, params(), { terminals: null, scope: null }));
  function updTerminals() {
    const P = R.P, V = R.V, el = $("dp-term");
    const kw = Math.min(P.terminal_kw, V.charge_kw);
    const per10 = kw * Math.max(10 - P.terminal_plug_min, 0) / 60;
    const perKm = R.totals.kwhPerKm || R.blocks.reduce((a, b) => a + b.kwhPerKm, 0) / Math.max(R.blocks.length, 1) || 1;
    const chosen = P.terminals || [];
    let h = `<p>電池が足りない車（区分 D、いま ${fmt(R.count.D)} 台）が長く待つ終点を、足りない分をいちばん減らせる順に選びます。</p>
      <p class="note">${esc(V.short)} が急速充電で受けられるのは最大 ${fmt(V.charge_kw)} kW です。${fmt(P.terminal_kw)} kW の充電器を置いても、10 分の待ち時間で入るのは ${fmt(per10, 1)} kWh（約 ${fmt(per10 / perKm, 0)} km 分）です。</p>`;
    if (chosen.length) h += `<div class="chips">${chosen.map((t) => `<button type="button" class="chipbtn" style="font:inherit" data-act="term" data-t="${t}" aria-pressed="true" title="押すと外す">${esc(termName(t))}　外す</button>`).join("")}</div>`;
    const stale = S.prop && S.prop.key !== propKey();
    h += `<button type="button" class="btn" data-act="propose"${R.count.D + R.count.C === 0 ? " disabled" : ""}>${S.prop ? "候補を計算し直す" : "候補を計算する"}</button>`;
    if (R.count.D + R.count.C === 0) h += `<p class="note">いまの条件では、電池が足りない車はありません。</p>`;
    if (S.prop && S.prop.sites) {
      if (stale) h += `<p class="note">条件を変えたので、下の候補は前の条件のものです。</p>`;
      h += S.prop.sites.length ? `<div class="tablewrap"><table class="tbl"><thead><tr><th>終点</th><th class="r">足りるようになる車（累計）</th><th class="r">1 日に入る電気</th><th class="r">同時につなぐ</th><th></th></tr></thead><tbody>${
        S.prop.sites.map((s, i) => `<tr><td>${i + 1}. ${esc(termName(s.terminal))}</td><td class="r">${fmt(s.fixed)} / ${fmt(S.prop.targets)} 台</td><td class="r">${fmt(s.kwh)} kWh</td><td class="r">${fmt(s.ports)} 台</td>
          <td><button type="button" class="chipbtn" style="font:inherit" data-act="term" data-t="${s.terminal}" aria-pressed="${chosen.includes(s.terminal) ? "true" : "false"}">${chosen.includes(s.terminal) ? "置いた" : "置く"}</button></td></tr>`).join("")}</tbody></table></div>
        <button type="button" class="linkbtn" data-act="termall">候補をすべて置く</button>`
        : `<p class="note">待ち時間に充電しても、足りるようになる車はありませんでした。車の取り替えか、電池の大きい車が要ります。</p>`;
    }
    el.innerHTML = h;
  }

  // ---------------------------------------------------------------- 前提とデータ
  const SRC = {
    diesel: ["資源エネルギー庁 石油製品価格調査", "https://www.enecho.meti.go.jp/statistics/petroleum_and_lpgas/pl007/"],
    tepco: ["東京電力エナジーパートナー 高圧の料金（2026 年 11 月）", "https://www.tepco.co.jp/ep/notice/pressrelease/2026/pdf/26x3202.pdf"],
    co2: ["環境省 算定方法・排出係数一覧", "https://policies.env.go.jp/earth/ghg-santeikohyo/calc.html"],
    env: ["環境省 EV バス・トラックの導入の資料", "https://www.env.go.jp/content/900444223.pdf"],
    ataj: ["商用車等の電動化促進事業（タクシー・バス）", "https://ataj.or.jp/subsidy/efv-f_taxibus_r7/"],
    yokohama: ["横浜市 EV バス等普及促進補助金", "https://www.city.yokohama.lg.jp/kurashi/machizukuri-kankyo/ondanka/hojo-sien/evbushojo.html"],
    mlit: ["国土交通省 電動バス導入ガイドライン", "https://www.mlit.go.jp/common/001265916.pdf"],
  };
  // [設定の名前, ラベル, 単位, 倍率, 刻み, 出どころ, 補足]
  const FIELDS = [
    ["h", "車と電池"],
    ["v:battery_kwh", "電池の容量", "kWh", 1, 1, null, "公表の諸元"],
    ["v:charge_kw", "急速充電で受けられる上限", "kW", 1, 5, null, "公表の諸元"],
    ["v:e_flat", "平らな道を走る電費（空調と補機を除く）", "kWh/km", 1, 0.05, "mlit", "ガイドラインの実測 0.93〜1.19 kWh/km に合うように置いた見込み"],
    ["v:aux_kw", "補機（空気圧縮機、パワステなど）", "kW", 1, 0.5, null, "見込み"],
    ["v:hvac.summer", "冷房の平均の電力", "kW", 1, 0.5, null, "見込み"],
    ["v:hvac.winter", "暖房の平均の電力", "kW", 1, 0.5, null, "見込み"],
    ["v:height", "車高", "m", 1, 0.01, null, "公表の諸元"],
    ["v:width", "車幅", "m", 1, 0.01, null, "公表の諸元"],
    ["reserve", "残しておく電池残量", "%", 100, 5, null, "これを下回る車を「足りない」と数える"],
    ["pax", "平均の乗客", "人", 1, 1, null, "1 人 60 kg で重さに入れる"],
    ["height_margin", "高さ制限に見込む余裕", "m", 1, 0.1],
    ["h", "充電"],
    ["depot_kw", "営業所の充電器 1 口の出力", "kW", 1, 10],
    ["buses_per_charger", "充電口 1 つを使う車の数", "台", 1, 1, "ataj", "国の補助は、車の台数が充電口の数以上であることが条件"],
    ["plug_min", "つなぐ・外すのにかかる時間", "分", 1, 1],
    ["terminal_kw", "折り返し場の充電器の出力", "kW", 1, 10],
    ["charge_eff", "充電の効率（受電から電池まで）", "%", 100, 1, null, "見込み"],
    ["h", "費用と CO2"],
    ["diesel_yen_l", "軽油の値段", "円/L", 1, 0.5, "diesel", "産業用の軽油インタンク、2026 年 10 月"],
    ["v:diesel.km_per_l", "ディーゼル車の燃費", "km/L", 1, 0.1, "env"],
    ["elec_yen_kwh", "電気の単価（電力量料金 + 再エネ賦課金）", "円/kWh", 1, 0.1, "tepco", "高圧 17.47 円 + 賦課金 4.18 円。燃料費調整は含まない"],
    ["demand_yen_kw_month", "電気の基本料金", "円/kW・月", 1, 10, "tepco"],
    ["v:price", "EV の車両の値段", "万円", 1e-4, 10, null, "税抜きの希望小売価格"],
    ["v:diesel.price", "ディーゼル車の値段", "万円", 1e-4, 10],
    ["v:subsidy", "国の補助（1 台）", "万円", 1e-4, 10, "ataj", "令和 7 年度補正の基準額。車両の差額までを数える"],
    ["local_subsidy", "自治体の上乗せ補助（1 台）", "万円", 1e-4, 10, "yokohama", "横浜市は上限 200 万円（GREEN×EXPO 2027 で使う車が対象）"],
    ["charger_cost", "充電器 1 口の本体", "万円", 1e-4, 10, "env"],
    ["charger_work", "充電器 1 口の工事", "万円", 1e-4, 10, "env"],
    ["charger_subsidy", "充電器への補助の割合", "%", 100, 5, "ataj"],
    ["maint_saving_yen_km", "整備費が安くなる分", "円/km", 1, 1, null, "公表の数字がないので 0"],
    ["co2_elec", "電気の CO2 排出係数", "kg/kWh", 1, 0.001, "co2", "全国平均係数"],
    ["years", "車を使う年数", "年", 1, 1],
  ];
  function buildForm() {
    $("da-form").innerHTML = FIELDS.map((f) => {
      if (f[0] === "h") return `<h3>${f[1]}</h3>`;
      const id = "f-" + f[0].replace(/[:.]/g, "_");
      const src = f[5] ? ` <a href="${SRC[f[5]][1]}" target="_blank" rel="noopener">${SRC[f[5]][0]}</a>` : "";
      return `<label for="${id}">${f[1]}${f[6] || src ? `<small>${f[6] ? esc(f[6]) : ""}${f[6] && src ? "。" : ""}${src}</small>` : ""}</label>
        <div class="in"><input type="number" id="${id}" data-f="${f[0]}" step="${f[4]}" inputmode="decimal"><span>${f[2]}</span></div>`;
    }).join("");
  }
  function getField(key) {
    if (key.startsWith("v:")) { let o = R.V; for (const k of key.slice(2).split(".")) o = o[k]; return o; }
    return R.P[key];
  }
  function setField(key, value) {
    if (!key.startsWith("v:")) { setP(key, value); return; }
    const base = Sim.vehicleOf({ vehicle: R.P.vehicle });
    const ov = Object.assign({}, S.P.vehicle_override || {});
    const path = key.slice(2).split(".");
    if (path.length === 1) { if (value === base[path[0]]) delete ov[path[0]]; else ov[path[0]] = value; }
    else { ov[path[0]] = Object.assign({}, base[path[0]], ov[path[0]] || {}, { [path[1]]: value }); }
    const P = Object.assign({}, S.P);
    if (Object.keys(ov).length) P.vehicle_override = ov; else delete P.vehicle_override;
    S.P = P;
  }
  function updData() {
    const P = R.P;
    $("da-vehicles").innerHTML = Sim.VEHICLES.map((v) => `<div class="vcard${v.id === P.vehicle ? " on" : ""}">
      <h3>${esc(v.name)}<small>${esc(v.size)}・${esc(v.status)}</small></h3>
      <ul>${v.notes.map((n) => `<li>${esc(n)}</li>`).join("")}</ul>
      <div class="srcs">${v.src.map(([t, u]) => `<a href="${u}" target="_blank" rel="noopener">${esc(t)}</a>`).join("")}</div>
      ${v.id === P.vehicle ? `<p class="note">いま、この車両で計算しています。</p>` : `<button type="button" class="btn ghost" data-act="vehicle" data-v="${v.id}">この車両で計算する</button>`}</div>`).join("");
    for (const f of FIELDS) {
      if (f[0] === "h") continue;
      const el = $("f-" + f[0].replace(/[:.]/g, "_"));
      if (el && document.activeElement !== el) { const v = getField(f[0]) * f[3]; el.value = +v.toFixed(4); }
    }
    $("f-width_block").checked = !!P.width_block;
    const wk = D.days.weekday, off = D.official || {};
    const tripKm = M.blocks.reduce((a, b) => a + b.tripKm, 0), allKm = M.blocks.reduce((a, b) => a + b.km, 0);
    const row = (k, a, b) => `<tr><td>${k}</td><td class="r">${a}</td><td class="r">${b}</td></tr>`;
    $("da-check").innerHTML = `<table class="tbl"><thead><tr><th>項目</th><th class="r">この計算</th><th class="r">公表値</th></tr></thead><tbody>
      ${row("平日に走る距離（お客を乗せる便）", `${fmt(tripKm)} km`, off.km_day ? `約 ${fmt(off.km_day)} km` : "―")}
      ${row("回送を入れた距離", `${fmt(allKm)} km（回送 ${pct(allKm ? 1 - tripKm / allKm : 0)}）`, "―")}
      ${row("平日に動く車", `${fmt(R.n)} 台`, off.vehicles ? `約 ${fmt(off.vehicles)} 両（持っている車）` : "―")}
      ${row("平日の便", `${fmt(wk.trips)} 便`, "―")}</tbody></table>
      ${off.note ? `<p class="note">${esc(off.note)}</p>` : ""}`;
    const m = D.method || {};
    $("da-method").innerHTML = [
      `時刻表（GTFS）から、平日・土曜・休日の代表の日の便を取り出しています。平日は ${esc(wk.date)} のダイヤです。`,
      `車 1 台の 1 日の動きは公開されていないので、便をつないで見積もっています（${esc(m.blocks || "")}）。同じ終点で折り返す、近い終点へ回送する、長くあくときは営業所へ戻る、の順につなぎます。`,
      `営業所は ${esc(m.depot_assign || "")}。回送の距離は ${esc(m.deadhead_distance || "")}。`,
      `電力量は、走る分（重さに比例）、坂の分（上りで使い、下りで一部が戻る）、空調と補機の分（時間に比例）を足しています。`,
      `道の条件は、経路の線を OpenStreetMap の道に重ねて読みます（重なった割合 ${pct(m.matched_share)}）。高さ制限、重さ制限、自動車専用道は「通れない」、道幅は「要確認」の印にしています。OSM に書かれていない制限は拾えません。`,
      `夜の充電は、入庫から翌朝の出庫までに、その日に使った分を入れ直します。時間をずらす場合は、余裕の少ない車から先に充電して、受電のピークがいちばん低くなる上限をさがします。`,
      `費用は、車両の値段の差（EV − ディーゼル）から補助を引き、充電器の費用を足したものです。電池の交換、受電設備の工事、運転士の作業の変化は入れていません。`,
      `1 年の電気は、春秋・夏・冬の電費を 4 か月ずつで平均しています。基本料金は、いま選んでいる季節のピークで数えています。`,
    ].map((s) => `<li>${s}</li>`).join("");
    const feed = D.feed || {};
    $("da-sources").innerHTML = `<ul class="plain">${(D.sources || []).map((s) =>
      `<li><a href="${esc(s.url)}" target="_blank" rel="noopener">${esc(s.name)}</a>${s.via ? `（${esc(s.via)}）` : ""}。${esc(s.license || "")}</li>`).join("")}</ul>
      <p class="note">${esc(D.notice || "")}</p>
      <p class="note">データを作った日: ${esc(D.generated || "")}${feed.feed_version ? `、時刻表の版: ${esc(feed.feed_version)}` : ""}${feed.feed_start_date ? `（${esc(feed.feed_start_date)}〜${esc(feed.feed_end_date || "")}）` : ""}。標高は国土地理院の標高タイル、道路と下地の地図は © OpenStreetMap contributors（ODbL）。</p>
      ${CITIES.length > 1 ? `<div class="chips">${CITIES.map((c) => `<button type="button" class="chipbtn" style="font:inherit" data-act="city" data-v="${c.key}" aria-pressed="${c.key === S.city ? "true" : "false"}">${esc(c.name)}</button>`).join("")}</div><p class="note" id="city-msg"></p>` : ""}`;
  }

  // ---------------------------------------------------------------- 操作
  const ACT = {
    tab: (el) => setTab(el.dataset.tab),
    vehicle: (el) => { const P = Object.assign({}, S.P); delete P.vehicle_override; S.P = P; setP("vehicle", el.dataset.v); update(); },
    season: (el) => { setP("season", el.dataset.v); update(); },
    soh: (el) => { setP("soh", +el.dataset.v); update(); },
    sort: (el) => { S.sort = el.dataset.v; press("c-sort", S.sort); updRouteTable(); },
    route: (el) => selectRoute(+el.dataset.r, true),
    pat: (el) => { S.pat = +el.dataset.p; updRoute(); drawSelection(); },
    block: (el) => { S.block = +el.dataset.b; for (const b of document.querySelectorAll(".blockrow")) b.setAttribute("aria-pressed", b === el ? "true" : "false"); socChart(S.block); },
    allblocks: () => { S.allBlocks = !S.allBlocks; updRoute(); },
    depot: (el) => { S.depot = +el.dataset.d; updDepot(); drawMarks(); const d = D.depots[S.depot]; map.panTo([d.lat, d.lon]); },
    show: (el) => { S.show[el.dataset.k] = !S.show[el.dataset.k]; updTools(); drawSelection(); drawMarks(); updLegend(); },
    fit: () => { map.fitBounds(layers.box, { padding: [20, 20] }); },
    zoom: (el) => { map.setView([+el.dataset.lat, +el.dataset.lon], 17); },
    propose: (el) => {
      el.disabled = true; el.textContent = "計算しています";
      setTimeout(() => {
        const res = Sim.proposeTerminals(M, Object.assign({}, params(), { terminals: [] }), 8);
        S.prop = { key: propKey(), sites: res.sites, targets: res.targets, fixed: res.fixed };
        updTerminals(); drawMarks();
      }, 30);
    },
    term: (el) => {
      const t = +el.dataset.t, cur = new Set(S.P.terminals || []);
      if (cur.has(t)) cur.delete(t); else cur.add(t);
      setP("terminals", [...cur]); if (!cur.size) setP("terminals", null);
      update();
    },
    termall: () => { setP("terminals", S.prop.sites.map((s) => s.terminal)); update(); },
    reset: () => { S.P = {}; S.prop = null; update(); },
    city: (el) => {
      const c = CITIES.find((x) => x.key === el.dataset.v);
      if (!c || c.key === S.city) return;
      const done = () => { if (window.EVR_DATA && window.EVR_DATA[c.key]) loadCity(c.key); else $("city-msg").textContent = `${c.name} のデータはまだありません。`; };
      if (window.EVR_DATA && window.EVR_DATA[c.key]) done(); else loadScript(c.file).then(done, done);
    },
  };
  document.addEventListener("click", (ev) => {
    const el = ev.target.closest("[data-act]");
    if (!el || el.disabled) return;
    const f = ACT[el.dataset.act];
    if (f) f(el, ev);
  });
  document.addEventListener("input", (ev) => {
    const el = ev.target;
    if (el.id === "c-count") {
      const n = +el.value, P = Object.assign({}, S.P), sc = Object.assign({}, P.scope || {});
      if (n >= R.eligible) delete sc.n; else sc.n = n;
      P.scope = sc; S.P = P; later();
    } else if (el.id === "route-q") { S.q = el.value; updRoute(); }
  });
  document.addEventListener("change", (ev) => {
    const el = ev.target;
    if (el.id === "c-midday") { setP("midday", el.checked); update(); }
    else if (el.id === "c-managed") { setP("managed", el.checked); update(); }
    else if (el.id === "f-width_block") { setP("width_block", el.checked); update(); }
    else if (el.dataset && el.dataset.f) {
      const f = FIELDS.find((x) => x[0] === el.dataset.f);
      const v = parseFloat(el.value);
      if (!f || !Number.isFinite(v) || v < 0) { updData(); return; }
      setField(f[0], v / f[3]);
      update();
    }
  });
  // 棒などに付けた説明（data-tip）を、指したところに出す
  const tipEl = $("tip");
  const tipShow = (ev) => {
    const el = ev.target.closest ? ev.target.closest("[data-tip]") : null;
    if (!el) { tipEl.hidden = true; return; }
    tipEl.textContent = el.dataset.tip; tipEl.hidden = false;
    const w = tipEl.offsetWidth;
    tipEl.style.left = Math.max(4, Math.min(ev.clientX + 12, window.innerWidth - w - 4)) + "px";
    tipEl.style.top = Math.max(4, ev.clientY - 36) + "px";
  };
  document.addEventListener("pointermove", tipShow);
  document.addEventListener("pointerdown", tipShow);
  document.addEventListener("pointerleave", () => { tipEl.hidden = true; });
  window.addEventListener("hashchange", () => { const t = location.hash.replace("#", ""); if (TABS.includes(t) && t !== S.tab) setTab(t); });
  // 明暗の切り替えと、パネルの幅が変わったときは描き直す（色と幅を取り直すため）
  const repaint = () => { if (!R) return; drawBase(); styleRoutes(); drawSelection(); drawMarks(); };
  window.matchMedia("(prefers-color-scheme: dark)").addEventListener("change", repaint);
  new MutationObserver(repaint).observe(document.documentElement, { attributes: true, attributeFilter: ["data-theme"] });
  let rsz = 0, lastW = 0;
  new ResizeObserver(() => {
    const w = $("panel").clientWidth;
    if (!R || w === lastW) return;
    lastW = w; clearTimeout(rsz); rsz = setTimeout(() => updPane(S.tab), 150);
  }).observe($("panel"));

  // ---------------------------------------------------------------- 起動
  function start(saved) {
    if (saved && typeof saved === "object" && saved.P) S = Object.assign(S, saved);
    const t = location.hash.replace("#", "");
    if (TABS.includes(t)) S.tab = t;
    loadCity(S.city || (CITIES[0] || {}).key);
  }
  if (window.claude && window.claude.hot && window.claude.hot.snapshot) window.claude.hot.snapshot(() => S);
  if (window.claude && window.claude.hot && window.claude.hot.ready) window.claude.hot.ready(start);
  else start((window.claude && window.claude.hot && window.claude.hot.data) || {});
})();
