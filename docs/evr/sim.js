/* 既存バス路線の EV 化シミュレータ: 計算の本体（画面を持たない。ブラウザでも Node でも動く）。
 *
 * データ（window.EVR_DATA[都市]。tsh.evr_build が作る）と設定（params）から、次を出す。
 *   1. 車 1 台の 1 日（仕業）ごとの電池残量の動きと、EV に置き換えられるかの区分
 *   2. 経路ごとの道の条件（道幅・高さ制限・重さ制限・自動車専用道）と、その車両が走れるか
 *   3. 営業所ごとの夜の充電（必要な電力量、充電器の数、受電のピーク。平準化あり・なし）
 *   4. 費用と CO2 の概算、折り返し場の充電器の候補
 *
 * 電力量の式（区間ごと）:
 *   走行        = 平地の電費 [kWh/km] × 距離 × (車の重さ ÷ 基準の重さ)
 *   坂          = 重さ × 9.80665 × (上り ÷ 駆動の効率 − 下り × 回生の効率) ÷ 3.6e6   [kWh]
 *   補機・空調  = (補機 [kW] + 空調 [kW]) × 時間
 * 道幅の目安は車両制限令 第 5 条（市街地。https://laws.e-gov.go.jp/law/336CO0000000265）から:
 *   対面通行は 車幅 ≦（車道幅 − 0.5 m）÷ 2、一方通行は 車幅 ≦ 車道幅 − 0.5 m。
 *   つまり対面通行は 2 × 車幅 + 0.5 m、一方通行は 車幅 + 0.5 m の車道幅が要る。
 *   歩道がなく路肩がはっきりしない道は、路面の幅から 1 m 引いた値で比べる（同条）。OSM では歩道の有無が
 *   わからない道が多いので、ここでは 0.5 m の方で見ている（甘めの判定）。
 *   エルガEV の幅はディーゼルのエルガと同じなので、いま大型車が走っている系統はそのまま通れる。
 *   道幅の印は「いま中型・小型で走っていて、大型の EV には替えられないかもしれない系統」を見つけるためのもの。
 *   そのため初期設定では道幅は「要確認」の印にとどめ、走れない扱いにはしない（width_block で変えられる）。
 */
(function (root, factory) {
  if (typeof module === "object" && module.exports) module.exports = factory();
  else root.EVRSim = factory();
})(typeof self !== "undefined" ? self : this, function () {
  "use strict";

  const TRIP = 0, DEADHEAD = 1, PULL_OUT = 2, PULL_IN = 3;
  const G = 9.80665;

  // ---------------------------------------------------------------- 車両（公表の諸元。出どころは vehicles[].src）
  const VEHICLES = [
    {
      id: "erga_ev", name: "いすゞ エルガEV（日野 ブルーリボン Z EV も同じ車）", short: "エルガEV", size: "大型",
      maker: "いすゞ自動車・日野自動車（ジェイ・バス製）", status: "販売中（エルガEV 2024 年 5 月、ブルーリボン Z EV 2024 年 10 月）",
      battery_kwh: 245.3, charge_kw: 50, width: 2.485, height: 3.33, length: 10.545, gvw_t: 16.09, empty_t: 12.24,
      capacity: 70, price: 59801800, subsidy: 28350000, motorroad_ok: false,
      e_flat: 0.80, aux_kw: 2.5, hvac: { mild: 1.0, summer: 7.0, winter: 9.0 },
      diesel: { name: "エルガ（ディーゼル）", price: 25076000, km_per_l: 2.7, height: 3.105, capacity: 79, gvw_t: 14.1 },
      notes: [
        "電池 245.3 kWh（社内参考値。型式指定の届出値は 242 kWh）、一充電走行距離 360 km（30 km/h 定速、国土交通省届出値）",
        "充電は CHAdeMO の急速充電で、受け入れは最大 50 kW。残量 20% → 80% に 3.2 時間（外気温 20℃、50 kW）",
        "全長 10.545 m × 全幅 2.485 m × 全高 3.33 m。屋根に電池があり、ディーゼルのエルガ（3.105 m）より 22.5 cm 高い",
        "車両総重量 15.9〜16.1 t、定員 67〜70 人（ディーゼルのエルガ都市型は 79 人）",
        "制限速度が 60 km/h を超える自動車専用道路は走れない（メーカーの諸元表の注記）",
        "価格 5,980 万円（税抜、東京地区希望小売価格）。国の補助の基準額（上限）は エルガEV 2,835 万円、ブルーリボン Z EV 3,162 万円（令和 7 年度補正）",
      ],
      src: [
        ["いすゞ ニュースリリース（2024-05-28）", "https://www.isuzu.co.jp/newsroom/details/20240528_1.html"],
        ["いすゞ 主要諸元表（LV828L1）", "https://www.isuzu.co.jp/support/data/pdf/bus/12shogen.pdf"],
        ["いすゞ エルガEV EV システム", "https://www.isuzu.co.jp/product/bus/erga_ev/ev_system.html"],
        ["補助対象車両一覧 いすゞ（日本自動車輸送技術協会）", "https://ataj.or.jp/wp-content/user-data/taxibus_r7/doc/R7_isuzu.pdf"],
        ["補助対象車両一覧 日野", "https://ataj.or.jp/wp-content/user-data/taxibus_r7/doc/R7_hino.pdf"],
      ],
    },
    {
      id: "epalette", name: "トヨタ e-Palette", short: "e-Palette", size: "小型（17 人）",
      maker: "トヨタ自動車", status: "販売中（2025 年 9 月、受注生産）",
      battery_kwh: 72.82, charge_kw: 90, width: 2.08, height: 2.65, length: 4.95, gvw_t: 3.9, empty_t: 2.95,
      capacity: 17, price: 26363636, subsidy: 15493000, motorroad_ok: false,
      e_flat: 0.28, aux_kw: 1.0, hvac: { mild: 0.5, summer: 3.0, winter: 4.0 },
      diesel: { name: "小型ディーゼルバス", price: 20000000, km_per_l: 5.0, height: 3.1, capacity: 36, gvw_t: 8.0 },
      notes: [
        "電池 72.82 kWh、急速充電は DC 90 kW で約 40 分（満充電の約 80%）、普通充電 AC 6 kW で約 12 時間",
        "全長 4.95 m × 全幅 2.08 m × 全高 2.65 m、車両重量 2.95 t、定員 17 人（座席 4 + 立席 12 + 運転者 1）、最高速度 80 km/h",
        "価格 2,900 万円（税込）から。国の補助の基準額（上限）は 1,549 万円（令和 7 年度補正）",
        "定員が小型路線バス（30 人台）の半分ほど。電費・補機の値と、比べる小型ディーゼルバスの値はこのアプリの見込み（公表値ではない）",
      ],
      src: [
        ["トヨタ ニュースリリース（2025-09-15）", "https://global.toyota/jp/newsroom/corporate/43305367.html"],
        ["補助対象車両一覧 トヨタ", "https://ataj.or.jp/wp-content/user-data/taxibus_r7/doc/R7_toyota.pdf"],
      ],
    },
    {
      id: "custom", name: "仮の車両（数字を自分で決める）", short: "仮の車両", size: "中型を想定",
      maker: "―", status: "未発売。国産の中型 EV 路線バスは 2026 年 12 月時点で売られていない",
      battery_kwh: 180, charge_kw: 90, width: 2.3, height: 3.2, length: 9.0, gvw_t: 12.0, empty_t: 9.0,
      capacity: 55, price: 50000000, subsidy: 22000000, motorroad_ok: false,
      e_flat: 0.65, aux_kw: 2.0, hvac: { mild: 1.0, summer: 6.0, winter: 7.5 },
      diesel: { name: "中型ディーゼルバス", price: 22000000, km_per_l: 3.6, height: 3.0, capacity: 60, gvw_t: 10.5 },
      notes: ["すべて仮の数字。下の「前提の数字」で変えて、もし国産の中型 EV が出たらどうなるかを試せる",
        "三菱ふそうと鴻海（Foxconn）の新会社が、国産の大型（MODEL T）と小型（MODEL U）の EV バスを 2027 年ごろから受注・販売する予定"],
      src: [["三菱ふそうと鴻海の新バスメーカー（バスとりっぷ）", "https://www.bus-trip.jp/magazine/aboutbus/64914"]],
    },
  ];

  // ---------------------------------------------------------------- 設定の初期値
  const DEFAULTS = {
    vehicle: "erga_ev",
    season: "summer",            // mild / summer / winter
    soh: 0.9,                    // 電池の健全度（新品 = 1.0）
    start_soc: 1.0,              // 出庫のときの残量
    reserve: 0.2,                // 残しておく残量（これを下回ったら「足りない」）
    pax: 15,                     // 平均の乗客数（人）。1 人 60 kg
    eta_drive: 0.85,             // 電池 → 車輪の効率（上りに使う）
    eta_regen: 0.60,             // 車輪 → 電池の効率（下りで戻る分）
    layover_hvac: 0.5,           // 折り返しで待つあいだの空調（走行中に対する割合）
    midday: true,                // 昼に営業所へ戻ったあいだに充電する
    depot_kw: 50,                // 営業所の充電器 1 口の出力（kW）
    plug_min: 10,                // つなぐ・外すのにかかる時間（分）。営業所
    charge_eff: 0.9,             // 受電 → 電池の効率
    managed: true,               // 夜の充電を平準化する（受電のピークを下げる）
    buses_per_charger: 1,        // 充電器 1 口あたりの車の数
    terminal_kw: 90,             // 折り返し場に置く充電器の出力（kW）。車の受け入れ上限までしか入らない
    terminal_plug_min: 3,        // 折り返し場でつなぐ・外すのにかかる時間（分）
    terminals: [],               // 充電器を置く終点（番号の配列）
    height_margin: 0.0,          // 高さ制限に対して見ておく余裕（m）
    width_block: false,          // 道幅が基準に足りない区間（合計 100 m 以上）のある経路を「走れない」として数える
    season_months: { mild: 4, summer: 4, winter: 4 },   // 年間の電力量を出すときの季節の長さ（月）
    scope: {},                   // EV にする範囲を絞る: { depot: 営業所の番号, route: 系統の番号, n: 台数 }。空ならすべて
    allow: ["A", "B", "C"],      // EV にする区分（A そのまま、B 昼の充電、C 折り返し場の充電）
    // 費用と CO2
    diesel_yen_l: 134.5, elec_yen_kwh: 21.65, demand_yen_kw_month: 2651.5,
    co2_diesel: 2.62, co2_elec: 0.423,
    charger_cost: 3000000, charger_work: 3500000, charger_subsidy: 0.5, local_subsidy: 0,
    maint_saving_yen_km: 0,      // 整備費がディーゼルより安くなる分（円/km）。公表値がないので初期値は 0
    years: 15,
  };
  const WIDTH_MIN_M = 30;        // これより短い狭い区間は数えない（地図の当てはめの誤差を拾わないため）
  const WIDTH_BLOCK_M = 100;     // width_block のとき、足りない区間がこれ以上あれば走れない扱い
  const SEASONS = { mild: "春・秋", summer: "夏（冷房）", winter: "冬（暖房）" };

  function vehicleOf(P) {
    const base = VEHICLES.find((v) => v.id === P.vehicle) || VEHICLES[0];
    return Object.assign({}, base, P.vehicle_override || {});
  }

  // ---------------------------------------------------------------- 線の復号
  /** Encoded Polyline Algorithm Format（精度 5 桁）→ [[緯度, 経度], …] */
  function decodePolyline(s) {
    const out = [];
    let i = 0, lat = 0, lon = 0;
    while (i < s.length) {
      for (let k = 0; k < 2; k++) {
        let shift = 0, result = 0, b;
        do { b = s.charCodeAt(i++) - 63; result |= (b & 0x1f) << shift; shift += 5; } while (b >= 0x20);
        const d = result & 1 ? ~(result >> 1) : result >> 1;
        if (k === 0) lat += d; else lon += d;
      }
      out.push([lat / 1e5, lon / 1e5]);
    }
    return out;
  }

  // ---------------------------------------------------------------- 下ごしらえ
  /** データを計算しやすい形にする（設定によらない部分）。 */
  function prepare(data) {
    const blocks = data.blocks.map((b, i) => {
      const legs = b.l;
      let km = 0, tripKm = 0, trips = 0;
      const byRoute = new Map();
      for (const lg of legs) {
        km += lg[3];
        if (lg[0] === TRIP) {
          trips++; tripKm += lg[3];
          const r = data.patterns[lg[4]].r;
          byRoute.set(r, (byRoute.get(r) || 0) + lg[3]);
        }
      }
      let main = -1, best = -1;
      for (const [r, v] of byRoute) if (v > best) { best = v; main = r; }
      const pats = [...new Set(legs.filter((lg) => lg[0] === TRIP).map((lg) => lg[4]))];
      return { i, depot: b.d, legs, km, tripKm, trips, byRoute, main, pats,
        start: legs.length ? legs[0][1] : 0, end: legs.length ? legs[legs.length - 1][2] : 0,
        firstTrip: (legs.find((lg) => lg[0] === TRIP) || [0, 0])[1] };
    });
    const routeBlocks = data.routes.map(() => []);
    blocks.forEach((b) => b.byRoute.forEach((km, r) => routeBlocks[r].push([b.i, km])));
    return { data, blocks, routeBlocks };
  }

  // ---------------------------------------------------------------- 道の条件
  /** 経路パターン 1 つが、その車両で走れるか。status: ok / check（要確認）/ ng。 */
  function roadCheck(pat, V, P) {
    const need2 = 2 * V.width + 0.5, need1 = V.width + 0.5;
    let ngM = 0, checkM = 0;
    const narrow = [];
    for (const r of pat.nw || []) {
      const need = r[4] ? need1 : need2;
      const st = r[2] >= need ? "ok" : r[3] >= need ? "check" : "ng";
      if (st === "ok") continue;
      if (st === "ng") ngM += r[1]; else checkM += r[1];
      narrow.push({ km: r[0], m: r[1], lo: r[2], hi: r[3], oneway: !!r[4], src: r[5], lat: r[6], lon: r[7], need, status: st });
    }
    const margin = P.height_margin || 0;
    const height = (pat.ht || []).filter((h) => h[0] < V.height + margin).map((h) => ({ limit: h[0], lat: h[1], lon: h[2], name: h[3] }));
    const weight = (pat.wt || []).filter((h) => h[0] < V.gvw_t).map((h) => ({ limit: h[0], lat: h[1], lon: h[2], name: h[3] }));
    const motorKm = V.motorroad_ok ? 0 : (pat.mo || 0);
    const reasons = [];
    if (height.length) reasons.push(`高さ制限 ${Math.min(...height.map((h) => h.limit)).toFixed(1)} m（車高 ${V.height.toFixed(2)} m${margin > 0 ? `、余裕 ${margin.toFixed(1)} m を見込む` : ""}）`);
    if (weight.length) reasons.push(`重さ制限 ${Math.min(...weight.map((h) => h.limit))} t（車両総重量 ${V.gvw_t} t）`);
    if (motorKm > 0.05) reasons.push(`自動車専用道 ${motorKm.toFixed(1)} km（60 km/h 超は走れない）`);
    const soft = [];
    const widthNg = ngM >= WIDTH_MIN_M, widthCheck = checkM >= WIDTH_MIN_M;
    if (widthNg && P.width_block && ngM >= WIDTH_BLOCK_M) reasons.push(`道幅が基準に足りない区間 ${Math.round(ngM)} m`);
    else if (widthNg) soft.push(`道幅が基準に足りない区間 ${Math.round(ngM)} m`);
    if (widthCheck) soft.push(`道幅の区分だけでは決められない区間 ${Math.round(checkM)} m`);
    const hard = reasons.length > 0;
    // level: 3 走れない、2 道幅が基準に足りない（要確認）、1 道幅の区分に幅があって決められない（要確認）、0 問題なし
    const level = hard ? 3 : widthNg ? 2 : widthCheck ? 1 : 0;
    return { status: hard ? "ng" : level ? "check" : "ok", level, reasons, soft, narrow, height, weight, motorKm, ngM, checkM,
      unknownKm: pat.uk || 0, matched: pat.m };
  }

  // ---------------------------------------------------------------- 1 台の 1 日
  function massKg(V, pax) { return V.empty_t * 1000 + pax * 60; }

  /** 区間 1 つの電力量（kWh）。便は乗客あり、回送は乗客なし・空調なし。 */
  function legEnergy(lg, model, V, P) {
    const hours = Math.max(lg[2] - lg[1], 0) / 60;
    const ref = massKg(V, DEFAULTS.pax);
    if (lg[0] === TRIP) {
      const pat = model.data.patterns[lg[4]];
      const m = massKg(V, P.pax);
      const slope = m * G * ((pat.up || 0) / P.eta_drive - (pat.dn || 0) * P.eta_regen) / 3.6e6;
      return V.e_flat * lg[3] * (m / ref) + slope + (V.aux_kw + V.hvac[P.season]) * hours;
    }
    const m = massKg(V, 0);
    return V.e_flat * lg[3] * (m / ref) + V.aux_kw * hours;
  }

  /**
   * 車 1 台の 1 日をたどる。opt.midday: 昼の入庫中に充電する。opt.terminals: 充電器のある終点（Set）。
   * 返り値: { used, minSoc, endKwh, need（夜に入れる電力量 kWh）, midKwh, termKwh, trace: [[分, 残量 0〜1]], mid: [[始, 終, kW]],
   *           term: [[終点, 始, 終, kW]] }
   */
  function simulateBlock(block, model, V, P, opt) {
    const cap = V.battery_kwh * P.soh;
    const full = cap * P.start_soc;
    let kwh = full, minKwh = full, used = 0, midKwh = 0, termKwh = 0;
    const trace = [], mid = [], term = [];
    const legs = block.legs;
    const push = (t) => trace.push([t, kwh / cap]);
    if (legs.length) push(legs[0][1]);
    for (let k = 0; k < legs.length; k++) {
      const lg = legs[k];
      if (k > 0) {
        const prev = legs[k - 1];
        const gap = lg[1] - prev[2];
        if (gap > 0) {
          if (prev[0] === PULL_IN) {
            // 営業所にいる。昼の充電
            if (opt.midday && gap > P.plug_min) {
              const kw = Math.min(P.depot_kw, V.charge_kw);
              const add = Math.min(kw * (gap - P.plug_min) / 60, full - kwh);
              if (add > 0.01) {
                const t0 = prev[2] + P.plug_min / 2;
                mid.push([t0, t0 + add / kw * 60, kw]);
                kwh += add; midKwh += add;
                push(t0); trace.push([t0 + add / kw * 60, kwh / cap]);
              }
            }
          } else {
            // 終点で待つ。空調は弱めに動かす
            const e = (V.aux_kw * 0.3 + V.hvac[P.season] * P.layover_hvac) * gap / 60;
            const at = lg[5];
            let add = 0;
            if (opt.terminals && opt.terminals.has(at) && gap > P.terminal_plug_min + 1) {
              const kw = Math.min(P.terminal_kw, V.charge_kw);
              add = Math.min(kw * (gap - P.terminal_plug_min) / 60, full - (kwh - e));
              if (add > 0.01) { term.push([at, prev[2], lg[1], kw, add]); termKwh += add; } else add = 0;
            }
            kwh += add - e; used += e;
            if (kwh < minKwh) minKwh = kwh;
            push(lg[1]);
          }
        }
      }
      const e = legEnergy(lg, model, V, P);
      kwh -= e; used += e;
      if (kwh < minKwh) minKwh = kwh;
      push(lg[2]);
    }
    return { used, minSoc: minKwh / cap, endKwh: kwh, need: Math.max(full - kwh, 0), midKwh, termKwh, trace, mid, term, cap };
  }

  // ---------------------------------------------------------------- 全体
  /** 区分: R（道の条件で走れない）、A（そのまま置き換えられる）、B（昼の入庫中の充電で足りる）、
   *        C（折り返し場の充電器で足りる）、D（電池が足りない。車を足すか運用を組み替える）。 */
  function run(model, Pin) {
    const P = Object.assign({}, DEFAULTS, Pin || {});
    const V = vehicleOf(P);
    const data = model.data;
    const pat = data.patterns.map((p) => roadCheck(p, V, P));
    const termSet = new Set(P.terminals || []);
    const blocks = model.blocks.map((b) => {
      const roadNg = b.pats.filter((i) => pat[i].status === "ng");
      const roadCheckN = b.pats.filter((i) => pat[i].status === "check").length;
      // 昼の充電や折り返し場の充電は、それが無いと足りない車だけが使う（足りる車は夜だけ充電する）
      let opt = { midday: false, terminals: null };
      const plain = simulateBlock(b, model, V, P, opt);
      let cat, sim = plain;
      if (plain.minSoc >= P.reserve) cat = "A";
      else {
        const optMid = { midday: true, terminals: null };
        const withMid = P.midday ? simulateBlock(b, model, V, P, optMid) : null;
        if (withMid && withMid.minSoc >= P.reserve) { cat = "B"; sim = withMid; opt = optMid; }
        else {
          const optTerm = { midday: !!P.midday, terminals: termSet };
          const withTerm = termSet.size ? simulateBlock(b, model, V, P, optTerm) : null;
          if (withTerm && withTerm.minSoc >= P.reserve) { cat = "C"; sim = withTerm; opt = optTerm; }
          else if (withTerm) { cat = "D"; sim = withTerm; opt = optTerm; }
          else if (withMid) { cat = "D"; sim = withMid; opt = optMid; }
          else cat = "D";
        }
      }
      const energyCat = cat;
      if (roadNg.length) cat = "R";
      // 電池が足りない車を、途中で充電済みの車と取り替えて走るとしたときに足す車の数（多めの見積もり）
      const usable = sim.cap * Math.max(P.start_soc - P.reserve, 0.05);
      const extra = energyCat === "D" ? Math.max(1, Math.ceil((sim.used - sim.midKwh - sim.termKwh) / usable) - 1) : 0;
      return { i: b.i, depot: b.depot, main: b.main, km: b.km, trips: b.trips, cat, energyCat, roadNg, roadCheckN, extra,
        used: sim.used, minSoc: sim.minSoc, need: sim.need, midKwh: sim.midKwh, termKwh: sim.termKwh,
        plainMinSoc: plain.minSoc, kwhPerKm: b.km > 0 ? plain.used / b.km : 0, sim, opt };
    });

    // EV にする車を選ぶ
    const allow = new Set(P.allow || ["A", "B", "C"]);
    let pool = blocks.filter((b) => allow.has(b.cat));
    const sc = P.scope || {};
    if (sc.depot != null) pool = pool.filter((b) => b.depot === sc.depot);
    if (sc.route != null) pool = pool.filter((b) => model.blocks[b.i].byRoute.has(sc.route));
    const eligible = pool.length;
    if (sc.n != null) {
      // 走行距離の長い車から（燃料の節約が大きい順）
      pool = pool.slice().sort((a, b) => b.km - a.km || a.i - b.i).slice(0, Math.max(0, sc.n | 0));
    }
    const ev = new Set(pool.map((b) => b.i));
    blocks.forEach((b) => { b.ev = ev.has(b.i); });

    const depots = data.depots.map((d, i) => depotCharging(i, blocks.filter((b) => b.ev && b.depot === i), model, V, P));
    const routes = data.routes.map((r, i) => routeSummary(i, model, blocks, pat));
    // 季節ごとの 1 日の電力量（電池に入れる側）。年間の費用は季節の長さで平均する
    const seasonKwh = {};
    for (const sn of Object.keys(SEASONS)) {
      const Ps = sn === P.season ? P : Object.assign({}, P, { season: sn });
      let sum = 0;
      for (const b of blocks) {
        if (!b.ev) continue;
        const r = sn === P.season ? b.sim : simulateBlock(model.blocks[b.i], model, V, Ps, b.opt);
        sum += r.need + r.midKwh + r.termKwh;
      }
      seasonKwh[sn] = sum;
    }
    const totals = economics(blocks, depots, model, V, P, seasonKwh);
    const count = { A: 0, B: 0, C: 0, D: 0, R: 0 };
    let extra = 0;
    blocks.forEach((b) => { count[b.cat]++; if (b.cat === "D") extra += b.extra; });
    return { P, V, pat, blocks, depots, routes, totals, count, extra, n: blocks.length, nEv: ev.size, eligible };
  }

  function routeSummary(r, model, blocks, pat) {
    const data = model.data;
    const route = data.routes[r];
    const by = { A: 0, B: 0, C: 0, D: 0, R: 0 };
    let total = 0, evKm = 0;
    for (const [bi, km] of model.routeBlocks[r]) {
      by[blocks[bi].cat] += km; total += km;
      if (blocks[bi].ev) evKm += km;
    }
    const share = (c) => (total > 0 ? by[c] / total : 0);
    const pats = route.pat.map((i) => pat[i]);
    const wk = route.pat.map((i) => data.patterns[i].n[0] * data.patterns[i].km);
    const wsum = wk.reduce((a, b) => a + b, 0) || 1;
    const ngShare = pats.reduce((a, p, k) => a + (p.status === "ng" ? wk[k] : 0), 0) / wsum;
    const checkShare = pats.reduce((a, p, k) => a + (p.status === "check" ? wk[k] : 0), 0) / wsum;
    const roadLevel = pats.reduce((a, p, k) => (wk[k] > 0 || !a ? Math.max(a, p.level) : a), 0);
    const okShare = share("A") + share("B") + share("C");
    let status;
    if (total === 0) status = "none";                    // 平日に走らない系統
    else if (ngShare > 0.5) status = "road";             // 便の半分より多くが、この車両では走れない道を通る
    else if (okShare >= 0.995) status = "ok";
    else if (okShare >= 0.5) status = "partly";
    else status = "hard";
    const reasons = [...new Set(pats.flatMap((p) => p.reasons))];
    const soft = [...new Set(pats.flatMap((p) => p.soft))];
    return { r, status, share: { A: share("A"), B: share("B"), C: share("C"), D: share("D"), R: share("R") }, okShare,
      evShare: total > 0 ? evKm / total : 0, ngShare, checkShare, roadLevel, reasons, soft,
      blocks: model.routeBlocks[r].length, tripKm: total };
  }

  // ---------------------------------------------------------------- 営業所の充電
  const STEP = 10;      // 分

  /** 営業所 1 つの充電。夜（入庫 → 翌朝の出庫）に、その日使った分を入れ直す。 */
  function depotCharging(d, evBlocks, model, V, P) {
    const kw = Math.min(P.depot_kw, V.charge_kw);
    const eff = P.charge_eff;
    const sessions = evBlocks.map((b) => {
      const blk = model.blocks[b.i];
      const tin = blk.end + P.plug_min / 2;
      const tout = blk.start + 1440 - P.plug_min / 2;
      const can = Math.max(tout - tin, 0) / 60 * kw;
      return { i: b.i, tin, tout, need: Math.min(b.need, can), short: Math.max(b.need - can, 0) };
    });
    const nBins = 2880 / STEP;                       // 2 日ぶん（夜をまたぐ）
    const fixed = new Float64Array(nBins);          // 昼の充電（受電側の kW）
    let midKwh = 0;
    for (const b of evBlocks) {
      for (const [t0, t1, p] of b.sim.mid) { addLoad(fixed, t0, t1, p / eff); midKwh += (t1 - t0) / 60 * p; }
    }
    for (let k = 0; k < nBins / 2; k++) fixed[k + nBins / 2] += fixed[k];      // 翌日も同じ昼の充電
    const un = new Float64Array(nBins);
    for (const s of sessions) addLoad(un, s.tin, s.tin + s.need / kw * 60, kw / eff);
    const unCurve = fold(un, fixed);
    const unPeak = Math.max(0, ...unCurve);
    let mgCurve = unCurve, mgPeak = unPeak, mgConc = Math.ceil(unPeak * eff / kw - 1e-6);
    if (sessions.length) {
      const total = sessions.reduce((a, s) => a + s.need, 0);
      const t0 = Math.min(...sessions.map((s) => s.tin)), t1 = Math.max(...sessions.map((s) => s.tout));
      let lo = Math.max(total / eff / Math.max((t1 - t0) / 60, 1e-6), 0), hi = Math.max(unPeak, lo);
      let best = null;
      for (let it = 0; it < 18; it++) {
        const c = (lo + hi) / 2;
        const res = managed(sessions, fixed, c, kw, eff, nBins);
        if (res) { best = res; hi = c; } else lo = c;
      }
      if (!best) best = managed(sessions, fixed, hi * 1.001 + 1, kw, eff, nBins);
      if (best) { mgCurve = fold(best.load, fixed); mgPeak = Math.max(0, ...mgCurve); mgConc = best.conc; }
    }
    const use = P.managed ? { peak: mgPeak, curve: mgCurve } : { peak: unPeak, curve: unCurve };
    const n = evBlocks.length;
    // 充電口の数: 車の数 ÷ 1 口あたりの台数。ただし同時に充電する台数より少なくはできない
    const unConc = Math.ceil(unPeak * eff / kw - 1e-6);
    const chargers = Math.max(Math.ceil(n / Math.max(P.buses_per_charger, 1)), P.managed ? mgConc : unConc, n ? 1 : 0);
    const nightKwh = sessions.reduce((a, s) => a + s.need, 0);
    return { d, n, nightKwh, midKwh, gridKwh: (nightKwh + midKwh) / eff, chargers: n ? chargers : 0,
      unmanaged: { peak: unPeak, curve: unCurve }, managed: { peak: mgPeak, curve: mgCurve, concurrent: mgConc },
      peak: use.peak, curve: use.curve, short: sessions.filter((s) => s.short > 0.5).length,
      level: use.peak >= 2000 ? "特別高圧" : use.peak >= 50 ? "高圧" : "低圧", step: STEP };
  }

  function addLoad(arr, t0, t1, kw) {
    if (t1 <= t0) return;
    const a = Math.max(Math.floor(t0 / STEP), 0), b = Math.min(Math.ceil(t1 / STEP), arr.length);
    for (let k = a; k < b; k++) {
      const lo = Math.max(t0, k * STEP), hi = Math.min(t1, (k + 1) * STEP);
      if (hi > lo) arr[k] += kw * (hi - lo) / STEP;
    }
  }

  /** 2 日ぶんの負荷を 24 時間に重ねる（夜をまたぐ分を足す）。昼の充電は 1 日ぶんだけ足す。 */
  function fold(load, fixed) {
    const n = load.length / 2;
    const out = new Array(n);
    for (let k = 0; k < n; k++) out[k] = load[k] + load[k + n] + fixed[k];
    return out;
  }

  /** 受電の上限 cap（kW）の中で全車を朝までに充電できるか。できれば負荷の列を返す。余裕の少ない車から先に充電する。 */
  function managed(sessions, fixed, cap, kw, eff, nBins) {
    const rem = sessions.map((s) => s.need);
    const load = new Float64Array(nBins);
    let conc = 0;
    const order = sessions.map((_, k) => k);
    for (let k = 0; k < nBins; k++) {
      const t = k * STEP, tEnd = t + STEP;
      let avail = (cap - fixed[k]) * eff;           // 電池に入る側の kW
      const act = order.filter((j) => rem[j] > 1e-6 && sessions[j].tin < tEnd && sessions[j].tout > t);
      if (!act.length) continue;
      act.sort((a, b) => (sessions[a].tout - rem[a] / kw * 60) - (sessions[b].tout - rem[b] / kw * 60));
      let c = 0;
      for (const j of act) {
        if (avail <= 1e-9) break;
        const s = sessions[j];
        const minutes = Math.min(tEnd, s.tout) - Math.max(t, s.tin);
        if (minutes <= 0) continue;
        const p = Math.min(kw, avail, rem[j] / (minutes / 60));
        if (p <= 0) continue;
        rem[j] -= p * minutes / 60;
        load[k] += p / eff * minutes / STEP;
        avail -= p * minutes / STEP;
        c++;
      }
      if (c > conc) conc = c;
      for (const j of act) if (rem[j] > 0.05 && sessions[j].tout <= tEnd) return null;
    }
    return rem.every((r) => r <= 0.05) ? { load, conc } : null;
  }

  // ---------------------------------------------------------------- 費用と CO2
  /**
   * 年間の費用と CO2（概算）。電力量は季節ごとの値を季節の長さで平均する。
   * 基本料金は、選んだ季節の受電のピーク（営業所の合計）がそのまま契約電力に上乗せになるとして数える。
   * 車両の費用はディーゼル車との差額（更新の時期に EV を選んだときの追加分）。電池の交換費用は入れていない。
   */
  function economics(blocks, depots, model, V, P, seasonKwh) {
    const af = model.data.annual_factor || 300;
    const ev = blocks.filter((b) => b.ev);
    const km = ev.reduce((a, b) => a + b.km, 0) * af;
    const months = P.season_months || DEFAULTS.season_months;
    const msum = Object.keys(SEASONS).reduce((a, k) => a + (months[k] || 0), 0) || 1;
    const dayKm = ev.reduce((a, b) => a + b.km, 0);
    let dayKwh = 0;
    const seasonKwhPerKm = {};
    for (const k of Object.keys(SEASONS)) {
      dayKwh += (seasonKwh[k] || 0) * (months[k] || 0) / msum;
      seasonKwhPerKm[k] = dayKm > 0 ? (seasonKwh[k] || 0) / dayKm : 0;
    }
    const kwhBattery = dayKwh * af;
    const kwhGrid = kwhBattery / P.charge_eff;
    const dz = V.diesel;
    const litres = km / dz.km_per_l;
    const fuelYen = litres * P.diesel_yen_l;
    const energyYen = kwhGrid * P.elec_yen_kwh;
    const peakKw = depots.reduce((a, d) => a + d.peak, 0);
    const demandYen = peakKw * P.demand_yen_kw_month * 12;
    const maintYen = km * (P.maint_saving_yen_km || 0);
    const depotChargers = depots.reduce((a, d) => a + d.chargers, 0);
    const chargers = depotChargers + (P.terminals || []).length;
    const n = ev.length;
    const diff = V.price - dz.price;
    const vehicleExtra = n * diff;
    const vehicleSubsidy = n * Math.max(Math.min(V.subsidy + P.local_subsidy, Math.max(diff, 0)), 0);
    const chargerYen = chargers * (P.charger_cost + P.charger_work);
    const chargerSubsidy = chargerYen * P.charger_subsidy;
    const capex = vehicleExtra - vehicleSubsidy + chargerYen - chargerSubsidy;
    const saving = fuelYen + maintYen - energyYen - demandYen;
    const co2Diesel = litres * P.co2_diesel / 1000, co2Ev = kwhGrid * P.co2_elec / 1000;
    const all = blocks.reduce((a, b) => a + b.km, 0) * af;
    return { n, km, kmShare: all > 0 ? km / all : 0, kwhGrid, kwhPerKm: km > 0 ? kwhBattery / km : 0, seasonKwhPerKm, litres, fuelYen,
      energyYen, demandYen, maintYen, peakKw, chargers, depotChargers, vehicleExtra, vehicleSubsidy, chargerYen, chargerSubsidy,
      capex, saving, payback: saving > 0 ? Math.max(capex, 0) / saving : Infinity, lifetime: saving * P.years - capex,
      co2Diesel, co2Ev, co2Cut: co2Diesel - co2Ev, co2CutShare: co2Diesel > 0 ? 1 - co2Ev / co2Diesel : 0,
      yenPerKmDiesel: P.diesel_yen_l / dz.km_per_l, yenPerKmEv: km > 0 ? (energyYen + demandYen) / km : 0 };
  }

  // ---------------------------------------------------------------- 折り返し場の充電器の候補
  /**
   * 電池が足りない車（区分 D）が長く待つ終点を、足りない分をいちばん減らせる順に選ぶ。
   * 返り値: [{ terminal, fixed（これで足りるようになる台数の累計）, kwh（1 日に入る電力量）, visits, ports（同時につなぐ最大の台数） }]
   */
  function proposeTerminals(model, Pin, maxSites) {
    const P = Object.assign({}, DEFAULTS, Pin || {});
    const V = vehicleOf(P);
    const base = run(model, Object.assign({}, P, { terminals: [] }));
    const target = base.blocks.filter((b) => b.cat === "D").map((b) => model.blocks[b.i]);
    const chosen = [], out = [];
    // 車ごとの足りない分（kWh）。終点を 1 つ足したときは、その終点で待つ車だけ計算し直せばよい
    const lackOf = (b, set) => {
      const s = simulateBlock(b, model, V, P, { midday: P.midday, terminals: set });
      return Math.max(P.reserve - s.minSoc, 0) * s.cap;
    };
    const visits = new Map();
    target.forEach((b, j) => {
      const seen = new Set();
      for (let k = 1; k < b.legs.length; k++) {
        const prev = b.legs[k - 1], lg = b.legs[k];
        if (prev[0] !== PULL_IN && lg[1] - prev[2] > P.terminal_plug_min + 1 && lg[5] >= 0 && !seen.has(lg[5])) {
          seen.add(lg[5]);
          if (!visits.has(lg[5])) visits.set(lg[5], []);
          visits.get(lg[5]).push(j);
        }
      }
    });
    const lack = target.map((b) => lackOf(b, new Set()));
    const okCount = () => lack.filter((v) => v <= 1e-9).length;
    for (let n = 0; n < (maxSites || 8) && lack.some((v) => v > 1e-9); n++) {
      let best = null;
      for (const [t, js] of visits) {
        if (chosen.includes(t)) continue;
        const set = new Set([...chosen, t]);
        const after = js.map((j) => (lack[j] > 1e-9 ? lackOf(target[j], set) : 0));
        const gain = js.reduce((a, j, k) => a + (lack[j] - after[k]), 0);
        if (!best || gain > best.gain + 1e-9) best = { t, js, after, gain };
      }
      if (!best || best.gain < 1.0) break;
      chosen.push(best.t);
      best.js.forEach((j, k) => { lack[j] = best.after[k]; });
      out.push({ terminal: best.t, fixed: okCount(), remaining: target.length - okCount() });
    }
    const cur = { ok: okCount() };
    // 使われ方（1 日に入る電力量、同時につなぐ台数）
    const set = new Set(chosen);
    const use = new Map(chosen.map((t) => [t, { kwh: 0, visits: 0, ev: [] }]));
    for (const b of target) {
      const s = simulateBlock(b, model, V, P, { midday: P.midday, terminals: set });
      for (const [t, a, z, , add] of s.term) { const u = use.get(t); u.kwh += add; u.visits++; u.ev.push([a, 1], [z, -1]); }
    }
    for (const o of out) {
      const u = use.get(o.terminal);
      u.ev.sort((a, b) => a[0] - b[0] || a[1] - b[1]);
      let c = 0, mx = 0;
      for (const [, d] of u.ev) { c += d; if (c > mx) mx = c; }
      Object.assign(o, { kwh: u.kwh, visits: u.visits, ports: mx });
    }
    return { sites: out, targets: target.length, fixed: cur.ok };
  }

  return { TRIP, DEADHEAD, PULL_OUT, PULL_IN, VEHICLES, DEFAULTS, SEASONS, STEP, vehicleOf, decodePolyline, prepare, roadCheck,
    legEnergy, simulateBlock, depotCharging, run, proposeTerminals };
});
