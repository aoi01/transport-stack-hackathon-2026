// View for 終演時刻アラート (MCP Apps). The screen is the same as the web page (../web/app.js, ../web/core.js);
// this file only connects it to the host with the App class from @modelcontextprotocol/ext-apps
// (https://apps.extensions.modelcontextprotocol.io/api/modules/app.html): it applies tool results,
// tells the model what the user is looking at, follows the host's theme and opens links through the host.
import { App, applyDocumentTheme } from "@modelcontextprotocol/ext-apps";
import dataB64 from "./data.b64?raw";
import { mount } from "../../web/app.js";
import * as C from "../../web/core.js";

const app = new App({ name: "終演時刻アラート", version: "1.0.0" });
let D = null, ctl = null, pending = null;

async function loadData() {
  const bin = Uint8Array.from(atob(dataB64.trim()), (c) => c.charCodeAt(0));
  const stream = new Blob([bin]).stream().pipeThrough(new DecompressionStream("gzip"));
  return JSON.parse(await new Response(stream).text());
}

// tool result (structuredContent) -> screen state
function apply(sc) {
  if (!sc) return;
  if (!ctl) { pending = sc; return; }
  if (sc.custom_venue && sc.custom_venue.id) ctl.addVenue(sc.custom_venue);
  const patch = {};
  for (const k of ["venue", "day", "end", "attendees", "share", "spread", "view"]) if (sc[k] != null) patch[k] = sc[k];
  patch.clear = sc.clear ?? null;
  ctl.set(patch, true);
}

// user changed something on the screen -> tell the model (debounced)
let timer = null;
function tellModel(st) {
  clearTimeout(timer);
  timer = setTimeout(() => {
    const R = C.evaluate(D, { venue: st.venue, day: st.day, end: st.end, clear: st.clear ?? undefined, attendees: st.attendees, share: st.share, spread: st.spread });
    const text = `利用者が画面で見ている条件と結果：${C.lead(R)}（来場${R.attendees}人、公共交通${C.pc(R.share)}、退場${R.clear}分、客の住まい=${R.spread === "near" ? "会場の近くほど多い" : "県内に人口どおり"}、画面=${st.view}）`;
    app.updateModelContext({ content: [{ type: "text", text }] }).catch(() => {});
  }, 700);
}

// links open in the user's browser through the host
document.addEventListener("click", (e) => {
  const a = e.target.closest("a[href^='http']");
  if (!a) return;
  e.preventDefault();
  app.openLink({ url: a.href }).catch(() => {});
});

// host -> view (set before connect so the first result is not missed)
app.ontoolresult = (result) => apply(result && result.structuredContent);
app.onhostcontextchanged = (ctx) => {
  if (ctx && ctx.theme) { applyDocumentTheme(ctx.theme); if (ctl) ctl.set({}, true); }
};
app.connect().then(() => {
  const ctx = app.getHostContext();
  if (ctx && ctx.theme) { applyDocumentTheme(ctx.theme); if (ctl) ctl.set({}, true); }
}).catch(() => {});

loadData()
  .then((data) => {
    D = data;
    ctl = mount(D, { onChange: tellModel, nav: "app" });
    document.getElementById("prog").hidden = true;
    if (pending) apply(pending);
  })
  .catch((e) => { document.getElementById("prog").textContent = "データを読み込めませんでした（" + e.message + "）。"; });
