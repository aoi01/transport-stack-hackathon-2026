// Copies the built web page (dist/web.html) to ../web/index.html, the file published as the artifact.
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
const HERE = path.dirname(path.dirname(fileURLToPath(import.meta.url)));
const NOTE = "<!-- Built by `npm run build` in mcp-app/ from web.html, src/web.js, src/ui.js, src/ui.css and core.js. Edit those, not this file. -->";
const html = fs.readFileSync(path.join(HERE, "dist", "web.html"), "utf-8").replace("<head>", "<head>\n" + NOTE);
fs.writeFileSync(path.join(HERE, "..", "web", "index.html"), html);
console.log(`web/index.html: ${html.length} chars`);
