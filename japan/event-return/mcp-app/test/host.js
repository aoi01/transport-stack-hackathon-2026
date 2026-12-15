// Minimal MCP Apps host for local testing (the official reference host is ext-apps/examples/basic-host).
// Calls shuen_check on the local server, renders the ui:// resource in an iframe and forwards input/result via AppBridge.
import { AppBridge, PostMessageTransport } from "@modelcontextprotocol/ext-apps/app-bridge";
import { Client, StreamableHTTPClientTransport } from "@modelcontextprotocol/client";

const log = (m) => { document.getElementById("log").textContent += m + "\n"; };
const params = new URLSearchParams(location.search);
const args = JSON.parse(params.get("args") || "{}");
window.__ctx = [];
(async () => {
  const client = new Client({ name: "shuen-test-host", version: "1.0.0" });
  await client.connect(new StreamableHTTPClientTransport(new URL("http://localhost:3002/mcp")));
  const { tools } = await client.listTools();
  const tool = tools.find((t) => t.name === "shuen_check");
  const uri = tool._meta.ui.resourceUri;
  const res = await client.readResource({ uri });
  const html = res.contents[0].text;
  const iframe = document.getElementById("app");
  const caps = client.getServerCapabilities();
  const bridge = new AppBridge(client, { name: "shuen-test-host", version: "1.0.0" }, { openLinks: {}, serverTools: caps?.tools, serverResources: caps?.resources, updateModelContext: { text: {} } }, { hostContext: { theme: "light", platform: "web", displayMode: "inline" } });
  bridge.onupdatemodelcontext = async (p) => { window.__ctx.push(p.content?.[0]?.text || ""); return {}; };
  bridge.onopenlink = async (p) => { log("openLink " + p.url); return {}; };
  const initialized = new Promise((r) => { bridge.oninitialized = () => r(); });
  iframe.srcdoc = html;
  await new Promise((r) => iframe.addEventListener("load", r, { once: true }));
  await bridge.connect(new PostMessageTransport(iframe.contentWindow, iframe.contentWindow));
  await initialized;
  log("initialized");
  await bridge.sendToolInput({ arguments: args });
  const result = await client.callTool({ name: "shuen_check", arguments: args });
  await bridge.sendToolResult(result);
  log("result sent: " + JSON.stringify(result.structuredContent));
  window.__done = true;
})().catch((e) => { log("ERROR " + e.message); window.__err = String(e); });
