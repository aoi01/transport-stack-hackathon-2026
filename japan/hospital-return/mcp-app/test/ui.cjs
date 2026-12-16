// UI test: opens the local test host (test-dist/host.html served on :8770) with the MCP server on :3001,
// checks that the view applies the tool result, and saves screenshots.
const { chromium } = require("playwright");
(async () => {
  const b = await chromium.launch();
  const p = await b.newPage({ viewport: { width: 740, height: 1900 }, deviceScaleFactor: 1 });
  const errs = [];
  p.on("pageerror", (e) => errs.push("pageerror " + e.message));
  p.on("console", (m) => { if (m.type() === "error") errs.push("console " + m.text()); });
  const run = async (args, shot) => {
    await p.goto("http://localhost:8770/host.html?args=" + encodeURIComponent(JSON.stringify(args)));
    await p.waitForFunction(() => window.__done || window.__err, null, { timeout: 30000 });
    await p.waitForTimeout(1500);
    const f = p.frames().find((fr) => fr !== p.mainFrame());
    const lead = await f.evaluate(() => { const v = document.querySelector(".view.on"); return v.id + " | " + (v.querySelector(".lead")?.textContent || ""); });
    console.log("VIEW", lead);
    console.log("CTX", (await p.evaluate(() => window.__ctx.slice(-1)[0] || "")).slice(0, 160));
    await p.screenshot({ path: shot, fullPage: true });
  };
  await run({ hospital: "県立総合医療センター", stop: "近鉄四日市", finished_at: "11:30" }, "/home/claude/poc/shots/mcp-kyou.png");
  await run({ hospital: "済生会明和病院", view: "jigyosha" }, "/home/claude/poc/shots/mcp-jig.png");
  await run({ hospital: "伊賀市立上野総合市民病院" }, "/home/claude/poc/shots/mcp-yoyaku.png");
  console.log("ERRS", JSON.stringify(errs));
  await b.close();
})();
