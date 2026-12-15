// Smoke test: starts the server over stdio, lists tools, calls shuen_check and reads the UI resource.
import { Client } from "@modelcontextprotocol/client";
import { StdioClientTransport } from "@modelcontextprotocol/client/stdio";
import path from "node:path";
import { fileURLToPath } from "node:url";

const HERE = path.dirname(path.dirname(fileURLToPath(import.meta.url)));
const client = new Client({ name: "shuen-smoke", version: "1.0.0" });
await client.connect(new StdioClientTransport({ command: process.execPath, args: [path.join(HERE, "main.js"), "--stdio"] }));
const fail = (m) => { console.error("FAIL", m); process.exitCode = 1; };

const { tools } = await client.listTools();
console.log("tools:", tools.map((t) => t.name).join(", "));
const tool = tools.find((t) => t.name === "shuen_check");
const uri = tool?._meta?.ui?.resourceUri;
if (!uri) fail("shuen_check has no _meta.ui.resourceUri");

const list = await client.callTool({ name: "shuen_list_venues", arguments: {} });
console.log(list.content[0].text.split("\n").slice(0, 3).join("\n"), "\n...");

const r1 = await client.callTool({ name: "shuen_check", arguments: { venue: "えがお", day: "saturday", end_time: "21:00", attendees: 5000, transit_share: 30 } });
console.log(r1.content[0].text.split("\n").slice(0, 8).join("\n"), "\n...");
console.log("structured:", JSON.stringify(r1.structuredContent));
if (r1.structuredContent?.venue !== "egao") fail("venue not resolved");
if (!(r1.structuredContent?.ng_people > 0)) fail("no people counted");
if (r1.structuredContent?.share !== 0.3) fail("percent share not converted");

const r2 = await client.callTool({ name: "shuen_check", arguments: { venue: "熊本駅前の広場", lat: 32.7898, lon: 130.6887, end_time: "20:30", view: "chizu" } });
console.log("custom ->", r2.content[0].text.split("\n")[0]);
if (!r2.structuredContent?.custom_venue) fail("custom venue not returned");

const r3 = await client.callTool({ name: "shuen_check", arguments: { venue: "存在しない会場" } });
console.log("unknown ->", r3.content[0].text.split("\n")[0]);

const res = await client.readResource({ uri });
const c = res.contents[0];
console.log("resource:", c.mimeType, c.text.length, "chars");
if (!c.text.includes("<!DOCTYPE html>")) fail("resource is not html");
await client.close();
console.log(process.exitCode ? "SMOKE FAILED" : "SMOKE OK");
