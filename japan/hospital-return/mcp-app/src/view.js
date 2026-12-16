// MCP Apps view for 通院の帰り便ナビ. Uses the App class from @modelcontextprotocol/ext-apps
// (https://apps.extensions.modelcontextprotocol.io/api/modules/app.html) to receive tool results, follow the host's
// theme and display mode, tell the model what the user is looking at, and open links.
// Theming follows https://claude.com/docs/connectors/building/mcp-apps/transparent-theming
import { App, applyDocumentTheme, applyHostFonts, applyHostStyleVariables } from "@modelcontextprotocol/ext-apps";
import dataB64 from "./data.b64?raw";
import "./ui.css";
import { mountUI, skeleton } from "./ui.js";

const root = document.getElementById("app");
const doc = document.documentElement;
doc.dataset.host = "1"; // ui.css: transparent background, no page gutter
root.innerHTML = skeleton(true);

// availableDisplayModes: the view supports the compact inline card and the full tool in fullscreen
const app = new App({ name: "通院の帰り便ナビ", version: "2.0.0" }, { availableDisplayModes: ["inline", "fullscreen"] });
let ui = null, pending = null, connected = false, ctxTimer = null;

async function loadData() {
  const bin = Uint8Array.from(atob(dataB64.trim()), (c) => c.charCodeAt(0));
  const stream = new Blob([bin]).stream().pipeThrough(new DecompressionStream("gzip"));
  return JSON.parse(await new Response(stream).text());
}

const env = () => {
  const c = app.getHostContext() || {};
  return { displayMode: c.displayMode || "inline", canFullscreen: (c.availableDisplayModes || []).includes("fullscreen") };
};
// hostcontextchanged carries only the fields that changed; getHostContext() has the merged context
function applyHost(changed) {
  if (!changed) return;
  if (changed.theme) applyDocumentTheme(changed.theme);
  if (changed.styles?.variables) applyHostStyleVariables(changed.styles.variables);
  if (changed.styles?.css?.fonts) applyHostFonts(changed.styles.css.fonts);
  if (changed.safeAreaInsets) for (const [k, v] of Object.entries(changed.safeAreaInsets)) doc.style.setProperty("--safe-" + k[0], v + "px");
  doc.dataset.display = env().displayMode;
  if (ui) ui.setEnv(env());
}
async function goFullscreen() {
  try {
    const r = await app.requestDisplayMode({ mode: "fullscreen" });
    if (r.mode !== "fullscreen") return false;
    doc.dataset.display = "fullscreen";
    ui.setEnv({ displayMode: "fullscreen" });
    return true;
  } catch { return false; }
}
function tellModel(text) {
  if (!connected) return;
  clearTimeout(ctxTimer);
  ctxTimer = setTimeout(() => { app.updateModelContext({ content: [{ type: "text", text }] }).catch(() => {}); }, 600);
}

// listeners are set before connect() so that the first tool result is not missed
app.addEventListener("toolresult", (result) => {
  const sc = result && result.structuredContent;
  if (ui) ui.apply(sc); else pending = sc;
});
app.addEventListener("hostcontextchanged", applyHost);
app.connect().then(() => { connected = true; applyHost(app.getHostContext()); }).catch(() => {});

loadData()
  .then((D) => {
    ui = mountUI(root, D, { embedded: true, ...env(), onContext: tellModel, onFullscreen: goFullscreen, onOpenLink: (url) => app.openLink({ url }).catch(() => {}) });
    if (pending) ui.apply(pending); else ui.render();
  })
  .catch((e) => { root.innerHTML = '<div class="card"><p>データを読み込めませんでした（' + String(e.message).replace(/[<&]/g, "") + "）。</p></div>"; });
