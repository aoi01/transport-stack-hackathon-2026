// Packs ../web/data/*.json into src/data.b64 (gzip + base64). The view inflates it with DecompressionStream,
// so the UI resource needs no network access (MCP Apps iframes run with a deny-by-default CSP).
import fs from "node:fs";
import path from "node:path";
import zlib from "node:zlib";
import { fileURLToPath } from "node:url";
const HERE = path.dirname(path.dirname(fileURLToPath(import.meta.url)));
const DATA = path.join(HERE, "..", "web", "data");
const FILES = ["hospitals", "stops", "places", "profiles", "labels", "pharmacies", "feeds"];
const all = Object.fromEntries(FILES.map((f) => [f, JSON.parse(fs.readFileSync(path.join(DATA, f + ".json"), "utf-8"))]));
const gz = zlib.gzipSync(Buffer.from(JSON.stringify(all)), { level: 9 });
fs.writeFileSync(path.join(HERE, "src", "data.b64"), gz.toString("base64"));
console.log(`packed ${FILES.length} files: ${gz.length} bytes gzip`);
