// Smoke test: starts the server over stdio, lists tools, calls kaeri_plan and reads the UI resource.
import { Client } from "@modelcontextprotocol/client";
import { StdioClientTransport } from "@modelcontextprotocol/client/stdio";
import path from "node:path";
import { fileURLToPath } from "node:url";

const HERE = path.dirname(path.dirname(fileURLToPath(import.meta.url)));
const client = new Client({ name: "kaeri-smoke", version: "1.0.0" });
await client.connect(new StdioClientTransport({ command: process.execPath, args: [path.join(HERE, "main.js"), "--stdio"] }));
const fail = (m) => { console.error("FAIL", m); process.exitCode = 1; };

const { tools } = await client.listTools();
console.log("tools:", tools.map((t) => t.name).join(", "));
const plan = tools.find((t) => t.name === "kaeri_plan");
const uri = plan?._meta?.ui?.resourceUri;
if (!uri) fail("kaeri_plan has no _meta.ui.resourceUri");

const r1 = await client.callTool({ name: "kaeri_plan", arguments: { hospital: "県立総合医療センター", stop: "近鉄四日市", finished_at: "11:30" } });
console.log(r1.content[0].text.split("\n").slice(0, 6).join("\n"), "\n...");
console.log("structured:", JSON.stringify(r1.structuredContent));
if (r1.structuredContent?.stop !== "近鉄四日市") fail("stop not resolved");

const r2 = await client.callTool({ name: "kaeri_plan", arguments: { hospital: "市立四日市病院", view: "jigyosha" } });
console.log(r2.content[0].text.split("\n").filter((l) => l.startsWith("事業者") || l.includes("を") && l.includes("発にすると")).join("\n"));

const r3 = await client.callTool({ name: "kaeri_plan", arguments: { hospital: "存在しない病院" } });
console.log("unknown ->", r3.content[0].text.split("\n")[0]);

const res = await client.readResource({ uri });
const c = res.contents[0];
console.log("resource:", c.mimeType, c.text.length, "chars");
if (!c.text.includes("<!DOCTYPE html>")) fail("resource is not html");
await client.close();
console.log(process.exitCode ? "SMOKE FAILED" : "SMOKE OK");
