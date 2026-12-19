// 試験用: docs/evr のアプリをヘッドレスのブラウザで開き、4 つの画面が動くかを確かめて JSON で出す。
// 使い方: node tests/evr_ui_check.js http://127.0.0.1:8000/index.html
// Playwright の使い方: https://playwright.dev/docs/api/class-page
const { chromium } = require("playwright");

(async () => {
  const url = process.argv[2];
  const out = { errors: [], missing: [] };
  const browser = await chromium.launch();
  const open = async (width, height) => {
    const page = await (await browser.newContext({ viewport: { width, height } })).newPage();
    page.on("pageerror", (e) => out.errors.push(String(e.message)));
    page.on("requestfailed", (r) => { if (!/fonts\.(googleapis|gstatic)\.com/.test(r.url())) out.missing.push(r.url()); });
    page.on("response", (r) => { if (r.status() >= 400) out.missing.push(r.url()); });
    await page.goto(url, { waitUntil: "load" });
    await page.waitForSelector("#ov-tiles .tile", { timeout: 30000 });
    return page;
  };
  const p = await open(1280, 800);
  const text = (sel) => p.$eval(sel, (el) => el.textContent.trim());
  out.city = await text("#city-line");
  out.lead = await text("#ov-lead");
  out.tiles = await p.$$eval("#ov-tiles .tile", (els) => els.length);
  out.routeRows = await p.$$eval("#ov-routes tbody tr", (els) => els.length);
  out.mapLines = await p.evaluate(() => document.querySelectorAll("#map canvas").length);
  // 条件を変えると数字が変わる
  const before = await text("#ov-cats");
  await p.click("#c-vehicle button[data-v='custom']");
  out.changed = before !== (await text("#ov-cats"));
  await p.click("#c-vehicle button[data-v='erga_ev']");
  await p.click("#c-season button[data-v='winter']");
  // 系統
  await p.click("#tab-route");
  await p.fill("#route-q", "zzzz");
  out.noHit = await p.$$eval("#route-chips button", (els) => els.length);
  await p.fill("#route-q", "");
  await p.click("#route-chips button");
  await p.waitForSelector("#ch-soc svg");
  out.routeCharts = await p.$$eval("#pane-route .chart svg", (els) => els.length);
  out.blockRows = await p.$$eval("#pane-route .blockrow", (els) => els.length);
  await p.click("#ch-soc .ch-tablebtn");
  out.socTableRows = await p.$$eval("#ch-soc table tbody tr", (els) => els.length);
  await p.hover("#ch-soc svg");
  out.tip = await p.$eval("#ch-soc .ch-tip", (el) => !el.hidden && el.textContent.length > 0);
  // 営業所と充電
  await p.click("#tab-depot");
  out.depotRows = await p.$$eval("#dp-table tbody tr", (els) => els.length);
  out.loadChart = await p.$$eval("#ch-load svg", (els) => els.length);
  await p.click("[data-act='propose']");
  await p.waitForFunction(() => /計算し直す/.test(document.querySelector("[data-act='propose']").textContent), null, { timeout: 30000 });
  out.sites = await p.$$eval("#dp-term table tbody tr", (els) => els.length);
  if (out.sites) {
    await p.click("#dp-term [data-act='term']");
    out.terminalChosen = await p.$$eval("#dp-term .chips [data-act='term']", (els) => els.length);
  }
  // 前提とデータ
  await p.click("#tab-data");
  out.fields = await p.$$eval("#da-form input", (els) => els.filter((e) => e.value !== "").length);
  await p.fill("#f-v_battery_kwh", "500");
  await p.dispatchEvent("#f-v_battery_kwh", "change");
  await p.click("#tab-overview");
  out.leadBigBattery = await text("#ov-lead");
  out.hash = await p.evaluate(() => location.hash);
  // 幅 320 px で横にはみ出さない
  const m = await open(320, 640);
  out.narrow = await m.evaluate(() => [document.documentElement.scrollWidth, window.innerWidth]);
  await browser.close();
  process.stdout.write(JSON.stringify(out));
})().catch((e) => { process.stdout.write(JSON.stringify({ fatal: String(e && e.stack || e) })); process.exit(1); });
