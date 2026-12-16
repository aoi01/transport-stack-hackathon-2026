// UI test: opens the local test host (test-dist/host.html served on :8771) with the MCP server on :3002,
// checks that the view applies the tool result and tells the model what the user sees, and saves screenshots.
const { chromium } = require("playwright");
const OUT = process.env.SHOTS || "/tmp/shots";
(async () => {
  const b = await chromium.launch();
  const p = await b.newPage({ viewport: { width: 760, height: 1200 }, deviceScaleFactor: 1 });
  const errs = [];
  p.on("pageerror", (e) => errs.push("pageerror " + e.message));
  p.on("console", (m) => { if (m.type() === "error") errs.push("console " + m.text()); });
  const run = async (args, shot, act) => {
    await p.goto("http://localhost:8771/host.html?args=" + encodeURIComponent(JSON.stringify(args)));
    await p.waitForFunction(() => window.__done || window.__err, null, { timeout: 30000 });
    await p.waitForTimeout(1500);
    const f = p.frames().find((fr) => fr !== p.mainFrame());
    const info = await f.evaluate(() => { const v = document.querySelector(".view.on"); return v.id + " | venue=" + document.getElementById("vs").value + " end=" + document.getElementById("endv").textContent + " | " + (document.getElementById("lead").textContent || document.getElementById("maplead").textContent).slice(0, 140); });
    console.log("VIEW", info);
    if (act) { await act(f); await p.waitForTimeout(1500); console.log("CTX", (await p.evaluate(() => window.__ctx.slice(-1)[0] || "")).slice(0, 200)); }
    await p.screenshot({ path: shot, fullPage: true });
  };
  await run({ venue: "えがお", day: "saturday", end_time: "21:00" }, OUT + "/mcp-kekka.png", async (f) => {
    await f.$eval("#end", (el) => { el.value = 1170; el.dispatchEvent(new Event("input")); });
  });
  await run({ venue: "グランメッセ", end_time: "20:30", view: "chizu" }, OUT + "/mcp-chizu.png");
  await run({ venue: "熊本駅前", lat: 32.7898, lon: 130.6887, end_time: "21:30" }, OUT + "/mcp-custom.png");
  console.log("ERRS", JSON.stringify(errs));
  await b.close();
})();
