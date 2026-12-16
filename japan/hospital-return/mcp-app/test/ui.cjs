// UI test for the MCP Apps view. Starts the MCP server (:3001) and a static server for the built test host
// (test-dist, :8770), then drives the host with Playwright: the inline card for each view, the switch to fullscreen,
// the in-place fallback for hosts without fullscreen, light and dark, and widths down to 320px.
// Run with `npm run test:ui` (needs Playwright with Chromium). Screenshots go to test-shots/.
const { chromium } = require("playwright");
const { spawn } = require("node:child_process");
const http = require("node:http");
const fs = require("node:fs");
const path = require("node:path");

const HERE = path.dirname(__dirname);
const SHOTS = path.join(HERE, "test-shots");
const TYPES = { ".html": "text/html; charset=utf-8", ".js": "text/javascript", ".css": "text/css" };
let failed = 0;
const check = (ok, name, detail) => { if (!ok) failed++; console.log((ok ? "ok   " : "FAIL ") + name + (detail ? "  " + detail : "")); };

(async () => {
  fs.mkdirSync(SHOTS, { recursive: true });
  const mcp = spawn(process.execPath, [path.join(HERE, "main.js")], { env: { ...process.env, PORT: "3001" }, stdio: ["ignore", "pipe", "inherit"] });
  await new Promise((res, rej) => { mcp.stdout.on("data", (d) => String(d).includes("listening") && res()); mcp.on("exit", () => rej(new Error("MCP server exited"))); });
  const web = http.createServer((req, res) => {
    const f = path.join(HERE, "test-dist", decodeURIComponent(new URL(req.url, "http://x").pathname));
    if (!f.startsWith(path.join(HERE, "test-dist")) || !fs.existsSync(f) || fs.statSync(f).isDirectory()) { res.writeHead(404).end(); return; }
    res.writeHead(200, { "content-type": TYPES[path.extname(f)] || "application/octet-stream" }).end(fs.readFileSync(f));
  });
  await new Promise((r) => web.listen(8770, r));
  const b = await chromium.launch();
  const errs = [];
  try {
    const open = async ({ args, theme = "light", w = 720, fs: fsOK = true, vw = 1100, vh = 800 }) => {
      const p = await b.newPage({ viewport: { width: vw, height: vh }, deviceScaleFactor: 1 });
      p.on("pageerror", (e) => errs.push("pageerror " + e.message));
      p.on("console", (m) => { if (m.type() === "error") errs.push("console " + m.text()); });
      await p.goto("http://localhost:8770/host.html?" + new URLSearchParams({ args: JSON.stringify(args), theme, w: String(w), fs: fsOK ? "1" : "0" }));
      await p.waitForFunction(() => window.__done || window.__err, null, { timeout: 30000 });
      const f = p.frames().find((fr) => fr !== p.mainFrame());
      await f.waitForSelector(".card.ic, .kb", { timeout: 15000 });
      await p.waitForTimeout(900);
      return { p, f };
    };
    const fits = (f) => f.evaluate(() => document.documentElement.scrollWidth <= document.documentElement.clientWidth);
    const frameH = (p) => p.evaluate(() => document.getElementById("app").getBoundingClientRect().height);
    const docH = (f) => f.evaluate(() => document.documentElement.scrollHeight);

    // 1. inline card, 予約の時間を選ぶ, light, 720px
    let { p, f } = await open({ args: { hospital: "県立総合医療センター", stop: "近鉄四日市" } });
    check(await p.evaluate(() => window.__resourceMeta?.ui?.prefersBorder === false && window.__resourceMeta.ui.csp.resourceDomains.includes("https://assets.claude.ai")), "resource _meta.ui (prefersBorder false, font origin)");
    check(await f.evaluate(() => !!document.querySelector(".card.ic .hero-time") && !document.querySelector(".tabs")), "inline: compact card, no tabs");
    check(await f.evaluate(() => document.querySelectorAll(".card.ic button").length) === 1, "inline: one action");
    check(await f.evaluate(() => getComputedStyle(document.body).backgroundColor === "rgba(0, 0, 0, 0)"), "inline: transparent background");
    check(await f.evaluate(() => getComputedStyle(document.querySelector(".card")).backgroundColor === "rgb(255, 255, 255)" && getComputedStyle(document.documentElement).getPropertyValue("--color-background-secondary").trim() === "#F5F4ED"), "inline: host style variables applied");
    check(await fits(f), "inline 720: no horizontal overflow");
    check(Math.abs((await frameH(p)) - (await docH(f))) <= 2, "inline: frame follows content height", (await frameH(p)) + " vs " + (await docH(f)));
    check((await p.evaluate(() => window.__ctx.slice(-1)[0] || "")).includes("近鉄四日市"), "model context mentions the stop");
    await p.screenshot({ path: path.join(SHOTS, "inline-yoyaku.png"), fullPage: true });

    // 2. くわしく見る -> fullscreen
    await f.click('[data-act="expand"]');
    await p.waitForTimeout(700);
    check(await f.evaluate(() => document.documentElement.dataset.display === "fullscreen" && !!document.querySelector(".kb .tabs") && !!document.querySelector(".slots")), "fullscreen: full tool with tabs");
    check(await f.evaluate(() => getComputedStyle(document.body).paddingBottom === "88px"), "fullscreen: bottom safe area applied");
    check(await fits(f), "fullscreen: no horizontal overflow");
    await p.screenshot({ path: path.join(SHOTS, "fullscreen-yoyaku.png") });
    await f.click('[data-act="view"][data-v="kyou"]');
    await p.waitForTimeout(400);
    check(await f.evaluate(() => !!document.querySelector(".cmp .gt-bar")), "fullscreen: 診察のあと tab");
    await p.screenshot({ path: path.join(SHOTS, "fullscreen-kyou.png") });
    await f.click('[data-act="view"][data-v="jigyosha"]');
    await p.waitForTimeout(400);
    check(await f.evaluate(() => document.querySelectorAll(".rk-i").length === 20), "fullscreen: バス事業者向け tab");
    await p.screenshot({ path: path.join(SHOTS, "fullscreen-jigyosha.png") });
    await p.click("#close");
    await p.waitForTimeout(500);
    check(await f.evaluate(() => document.documentElement.dataset.display === "inline" && !!document.querySelector(".card.ic")), "closing fullscreen returns to the card");
    await p.close();

    // 3. inline card, 診察のあと, dark, 360px
    ({ p, f } = await open({ args: { hospital: "県立総合医療センター", stop: "近鉄四日市", finished_at: "11:30" }, theme: "dark", w: 360, vw: 392 }));
    check(await f.evaluate(() => document.querySelectorAll(".card.ic .gt-bar").length === 2), "inline 診察のあと: two bars");
    check(await f.evaluate(() => document.documentElement.dataset.theme === "dark" && getComputedStyle(document.querySelector(".card")).backgroundColor === "rgb(48, 48, 46)"), "dark theme applied");
    check(await fits(f), "inline 360: no horizontal overflow");
    await p.screenshot({ path: path.join(SHOTS, "inline-kyou-dark-360.png"), fullPage: true });
    await p.close();

    // 4. inline card, バス事業者向け, 320px
    ({ p, f } = await open({ args: { hospital: "済生会明和病院", view: "jigyosha" }, w: 320, vw: 352 }));
    check(await f.evaluate(() => !!document.querySelector(".card.ic .dist")), "inline バス事業者向け: distribution bar");
    check(await fits(f), "inline 320: no horizontal overflow");
    check(await f.evaluate(() => [...document.querySelectorAll("button")].every((x) => x.getBoundingClientRect().height >= 44)), "inline: tap target at least 44px");
    await p.screenshot({ path: path.join(SHOTS, "inline-jigyosha-320.png"), fullPage: true });
    await p.close();

    // 5. a host without fullscreen: the full tool opens in place and can be folded back
    ({ p, f } = await open({ args: { hospital: "市立四日市病院" }, fs: false }));
    await f.click('[data-act="expand"]');
    await p.waitForTimeout(700);
    check(await f.evaluate(() => document.documentElement.dataset.display === "inline" && !!document.querySelector(".kb .tabs") && !!document.querySelector('[data-act="collapse"]')), "no fullscreen: opens in place");
    check(Math.abs((await frameH(p)) - (await docH(f))) <= 2, "no fullscreen: frame follows content height");
    await p.screenshot({ path: path.join(SHOTS, "inplace-yoyaku.png"), fullPage: true });
    await f.click('[data-act="collapse"]');
    await p.waitForTimeout(400);
    check(await f.evaluate(() => !!document.querySelector(".card.ic")), "no fullscreen: folds back to the card");
    await p.close();

    check(errs.length === 0, "no console or page errors", JSON.stringify(errs));
  } finally {
    await b.close();
    web.close();
    mcp.kill();
  }
  console.log(failed ? "UI TEST FAILED (" + failed + ")" : "UI TEST OK");
  process.exit(failed ? 1 : 0);
})().catch((e) => { console.error(e); process.exit(1); });
