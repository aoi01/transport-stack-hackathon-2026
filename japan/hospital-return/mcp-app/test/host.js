// Minimal MCP Apps host for local testing (the official reference host is ext-apps/examples/basic-host).
// Calls kaeri_plan on the local server, renders the ui:// resource in an iframe and talks to it through AppBridge
// (https://apps.extensions.modelcontextprotocol.io/api/modules/app-bridge.html). It stands in for Claude:
// the host context carries Claude's style variables, the inline frame follows the view's reported height,
// and a display-mode request switches to a fullscreen layout with a composer over the bottom edge.
import { AppBridge, PostMessageTransport } from "@modelcontextprotocol/ext-apps/app-bridge";
import { Client, StreamableHTTPClientTransport } from "@modelcontextprotocol/client";
import { DARK, LIGHT } from "./claude-tokens.js";

const log = (m) => { document.getElementById("log").textContent += m + "\n"; };
const params = new URLSearchParams(location.search);
const args = JSON.parse(params.get("args") || "{}");
const theme = params.get("theme") === "dark" ? "dark" : "light";
const canFullscreen = params.get("fs") !== "0"; // fs=0 stands in for a host without fullscreen
document.documentElement.dataset.theme = theme;
if (params.get("w")) document.documentElement.style.setProperty("--w", params.get("w") + "px");
window.__ctx = [];
window.__sizes = [];

let mode = "inline";
const hostContext = () => ({
  theme,
  platform: "web",
  locale: "ja-JP",
  displayMode: mode,
  availableDisplayModes: canFullscreen ? ["inline", "fullscreen"] : ["inline"],
  styles: { variables: theme === "dark" ? DARK : LIGHT },
  // in fullscreen the composer covers the bottom 88px of the frame
  safeAreaInsets: { top: 0, right: 0, bottom: mode === "fullscreen" ? 88 : 0, left: 0 },
});

(async () => {
  const client = new Client({ name: "kaeri-test-host", version: "2.0.0" });
  await client.connect(new StreamableHTTPClientTransport(new URL(params.get("mcp") || "http://localhost:3001/mcp")));
  const { tools } = await client.listTools();
  const tool = tools.find((t) => t.name === "kaeri_plan");
  const uri = tool._meta.ui.resourceUri;
  const res = await client.readResource({ uri });
  window.__resourceMeta = res.contents[0]._meta;
  const iframe = document.getElementById("app");
  const caps = client.getServerCapabilities();
  const bridge = new AppBridge(client, { name: "kaeri-test-host", version: "2.0.0" }, { openLinks: {}, serverTools: caps?.tools, serverResources: caps?.resources, updateModelContext: { text: {} } }, { hostContext: hostContext() });
  const setMode = (m) => {
    mode = m;
    document.body.classList.toggle("fs", m === "fullscreen");
    bridge.setHostContext(hostContext());
  };
  bridge.onupdatemodelcontext = async (p) => { window.__ctx.push(p.content?.[0]?.text || ""); return {}; };
  bridge.onopenlink = async (p) => { log("openLink " + p.url); return {}; };
  bridge.onsizechange = ({ height }) => { window.__sizes.push(height); if (mode === "inline" && height) iframe.style.height = height + "px"; };
  bridge.onrequestdisplaymode = async ({ mode: m }) => {
    if (m === "fullscreen" && !canFullscreen) return { mode };
    setMode(m);
    return { mode };
  };
  document.getElementById("close").addEventListener("click", () => setMode("inline"));
  const initialized = new Promise((r) => { bridge.oninitialized = () => r(); });
  iframe.srcdoc = res.contents[0].text;
  await new Promise((r) => iframe.addEventListener("load", r, { once: true }));
  await bridge.connect(new PostMessageTransport(iframe.contentWindow, iframe.contentWindow));
  await initialized;
  log("initialized");
  await bridge.sendToolInput({ arguments: args });
  const result = await client.callTool({ name: "kaeri_plan", arguments: args });
  await bridge.sendToolResult(result);
  log("result sent: " + JSON.stringify(result.structuredContent));
  window.__done = true;
})().catch((e) => { log("ERROR " + e.message); window.__err = String(e); });
