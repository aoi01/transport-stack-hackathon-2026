// 試験用: docs/evr/sim.js を Node で動かして、結果を JSON で出す（tests/test_evr_sim.py が読む）。
// 使い方: node tests/evr_sim_check.js <data/sample.js>
const fs = require("fs");
const path = require("path");
const S = require(path.join(__dirname, "..", "docs", "evr", "sim.js"));

function load(file) {
  const window = {};
  new Function("window", fs.readFileSync(file, "utf8"))(window);
  const keys = Object.keys(window.EVR_DATA);
  return window.EVR_DATA[keys[0]];
}

const out = {};
const data = load(process.argv[2]);
const model = S.prepare(data);

// ---- 線の復号
const pts = S.decodePolyline(data.patterns[0].line);
out.polyline = { n: pts.length, first: pts[0], last: pts[pts.length - 1] };

// ---- 区間の電力量（手で作った 1 区間）
const tiny = {
  annual_factor: 300,
  depots: [{ name: "D", lat: 35, lon: 139 }],
  terminals: [{ name: "T0", lat: 35, lon: 139 }, { name: "T1", lat: 35.01, lon: 139 }],
  routes: [{ name: "x", long: "x", pat: [0, 1], trips: [0, 0, 0], km: [0, 0, 0], depot: 0 }],
  patterns: [
    { r: 0, km: 10, run: 30, n: [1, 0, 0], up: 100, dn: 0, nw: [], ht: [], wt: [], mo: 0, uk: 0, m: 1 },
    { r: 0, km: 10, run: 30, n: [1, 0, 0], up: 0, dn: 100, nw: [], ht: [], wt: [], mo: 0, uk: 0, m: 1 },
  ],
  blocks: [],
};
const V = S.vehicleOf({ vehicle: "erga_ev" });
const P0 = Object.assign({}, S.DEFAULTS, { season: "mild" });
out.leg = {
  up: S.legEnergy([S.TRIP, 0, 30, 10, 0, 0, 1], { data: tiny }, V, P0),
  down: S.legEnergy([S.TRIP, 0, 30, 10, 1, 1, 0], { data: tiny }, V, P0),
  deadhead: S.legEnergy([S.DEADHEAD, 0, 30, 10, -1, 0, 1], { data: tiny }, V, P0),
  summer: S.legEnergy([S.TRIP, 0, 30, 10, 0, 0, 1], { data: tiny }, V, Object.assign({}, P0, { season: "summer" })),
  vehicle: { e_flat: V.e_flat, empty_t: V.empty_t, aux_kw: V.aux_kw, hvac: V.hvac, battery_kwh: V.battery_kwh, charge_kw: V.charge_kw },
};

// ---- 昼の充電で足りる車（B）と、折り返し場の充電で足りる車（C）
function trips(t0, n, gap) {
  const legs = [];
  let t = t0;
  for (let k = 0; k < n; k++) {
    legs.push([S.TRIP, t, t + 30, 10, k % 2, k % 2, 1 - (k % 2)]);
    t += 30 + gap;
  }
  return legs;
}
function blockWithBreak() {
  const a = trips(360, 8, 5);                       // 6:00 から 8 便
  const endA = a[a.length - 1][2];
  const b = trips(endA + 20 + 240 + 20, 8, 5);     // 入庫して 4 時間あけて 8 便
  return { d: 0, l: [[S.PULL_OUT, 340, 360, 3, -1, -1, 0], ...a, [S.PULL_IN, endA, endA + 20, 3, -1, a[a.length - 1][6], -1],
    [S.PULL_OUT, b[0][1] - 20, b[0][1], 3, -1, -1, 0], ...b, [S.PULL_IN, b[b.length - 1][2], b[b.length - 1][2] + 20, 3, -1, b[b.length - 1][6], -1]] };
}
function blockWithLayovers() {
  const a = trips(360, 18, 30);                     // 各終点で 30 分待つ
  return { d: 0, l: [[S.PULL_OUT, 340, 360, 3, -1, -1, 0], ...a, [S.PULL_IN, a[a.length - 1][2], a[a.length - 1][2] + 20, 3, -1, a[a.length - 1][6], -1]] };
}
const two = Object.assign({}, tiny, { blocks: [blockWithBreak(), blockWithLayovers()] });
const m2 = S.prepare(two);
const cats = (P) => S.run(m2, Object.assign({ season: "mild" }, P)).blocks.map((b) => b.cat);
out.cats = {
  big: cats({ vehicle_override: { battery_kwh: 2000 } }),
  plain: cats({}),
  no_midday: cats({ midday: false }),
  terminals: cats({ terminals: [0, 1] }),
  terminals_no_midday: cats({ midday: false, terminals: [0, 1] }),
  tiny: cats({ vehicle_override: { battery_kwh: 30 }, terminals: [0, 1] }),
};
{
  const r = S.run(m2, { season: "mild", terminals: [0, 1] });
  out.cat_detail = r.blocks.map((b) => ({ cat: b.cat, minSoc: b.minSoc, plainMinSoc: b.plainMinSoc, need: b.need, mid: b.midKwh,
    term: b.termKwh, used: b.used, extra: b.extra, cap: b.sim.cap, traceOk: b.sim.trace.every((p, i, a) => i === 0 || p[0] >= a[i - 1][0]) }));
  out.extra_plain = S.run(m2, { season: "mild", midday: false }).extra;
}
// 電池を大きくすると「足りない」は増えない
out.monotone = [60, 120, 180, 245.3, 400, 800].map((kwh) =>
  S.run(model, { season: "winter", vehicle_override: { battery_kwh: kwh } }).blocks.filter((b) => b.energyCat === "D").length);

// ---- 道の条件（作りものの町）
function roads(P) {
  const r = S.run(model, P);
  return data.routes.map((rt, i) => ({ name: rt.name, status: r.routes[i].status, level: r.routes[i].roadLevel,
    reasons: r.routes[i].reasons, soft: r.routes[i].soft }));
}
out.roads = {
  erga: roads({ season: "mild" }),
  erga_block: roads({ season: "mild", width_block: true }),
  epalette: roads({ season: "mild", vehicle: "epalette" }),
  low_free: roads({ season: "mild", vehicle_override: { height: 3.0, motorroad_ok: true } }),
  margin: roads({ season: "mild", vehicle_override: { height: 3.0, motorroad_ok: true }, height_margin: 0.3 }),
};
out.road_counts = { erga: S.run(model, { season: "mild" }).count, free: S.run(model, { season: "mild", vehicle_override: { height: 3.0, motorroad_ok: true } }).count };

// ---- 営業所の充電
function depot(P) {
  const r = S.run(model, P);
  const d = r.depots[0];
  const kwh = (curve) => curve.reduce((a, v) => a + v, 0) * d.step / 60;
  return { n: d.n, grid: d.gridKwh, night: d.nightKwh, mid: d.midKwh, unKwh: kwh(d.unmanaged.curve), mgKwh: kwh(d.managed.curve),
    unPeak: d.unmanaged.peak, mgPeak: d.managed.peak, peak: d.peak, chargers: d.chargers, short: d.short, level: d.level,
    bins: d.curve.length, conc: d.managed.concurrent, needSum: r.blocks.filter((b) => b.ev).reduce((a, b) => a + b.need, 0) };
}
out.depot = {
  managed: depot({ season: "mild" }),
  unmanaged: depot({ season: "mild", managed: false }),
  shared: depot({ season: "mild", buses_per_charger: 2 }),
  slow: depot({ season: "mild", depot_kw: 20 }),
};

// ---- 費用
{
  const r = S.run(model, { season: "mild" });
  const t = r.totals;
  out.econ = { t: Object.assign({}, t, { payback: Number.isFinite(t.payback) ? t.payback : null }), P: r.P,
    V: { price: r.V.price, subsidy: r.V.subsidy, diesel: r.V.diesel }, af: data.annual_factor,
    dayKm: r.blocks.filter((b) => b.ev).reduce((a, b) => a + b.km, 0), nEv: r.nEv, n: r.n };
  const w = S.run(model, { season: "winter" });
  out.econ_winter = { kwhPerKm: w.totals.kwhPerKm, season: w.totals.seasonKwhPerKm, nEv: w.nEv };
  const mt = S.run(model, { season: "mild", maint_saving_yen_km: 10 });
  out.econ_maint = { saving: mt.totals.saving, maint: mt.totals.maintYen, km: mt.totals.km };
}

// ---- EV にする範囲
{
  const all = S.run(model, { season: "mild" });
  const pool = all.blocks.filter((b) => b.ev).sort((a, b) => b.km - a.km || a.i - b.i);
  const c3 = S.run(model, { season: "mild", scope: { n: 3 } });
  const rt = S.run(model, { season: "mild", scope: { route: 0 } });
  const none = S.run(model, { season: "mild", scope: { n: 0 } });
  const dp = S.run(model, { season: "mild", scope: { depot: 0, n: 2 } });
  out.scope = { all: all.nEv, eligible: all.eligible, depotN: dp.nEv, depotEligible: dp.eligible, pool3: pool.slice(0, 3).map((b) => b.i), count3: c3.blocks.filter((b) => b.ev).map((b) => b.i).sort((a, b) => a - b),
    route: rt.blocks.filter((b) => b.ev).every((b) => model.blocks[b.i].byRoute.has(0)), routeN: rt.nEv,
    none: { n: none.nEv, capex: none.totals.capex, peak: none.totals.peakKw, chargers: none.totals.chargers } };
}

// ---- 折り返し場の充電器の候補
{
  const P = { season: "winter", soh: 0.8 };
  const base = S.run(model, P);
  const prop = S.proposeTerminals(model, P, 5);
  const after = S.run(model, Object.assign({}, P, { terminals: prop.sites.map((s) => s.terminal) }));
  out.propose = { targets: prop.targets, sites: prop.sites, fixed: prop.fixed, dBefore: base.count.D, dAfter: after.count.D,
    cAfter: after.count.C, nTerminals: data.terminals.length };
}

process.stdout.write(JSON.stringify(out));
