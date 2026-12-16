// Makes mcp-app.html from the web page (../web/index.html), so the artifact and the MCP Apps view share one markup.
// Changes: no Google Fonts (the iframe CSP blocks outside hosts), no hash links, and the loader script is replaced
// by src/view.js, which reads the data embedded at build time and talks to the host with the ext-apps App class.
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
const HERE = path.dirname(path.dirname(fileURLToPath(import.meta.url)));
let html = fs.readFileSync(path.join(HERE, "..", "web", "index.html"), "utf-8");
const cut = (re, what) => { if (!re.test(html)) throw new Error("make-html: " + what + " not found"); html = html.replace(re, ""); };
cut(/<link rel="preconnect"[^>]*>\n?/g, "preconnect");
cut(/<link href="https:\/\/fonts\.googleapis\.com[^>]*>\n?/, "font link");
cut(/<meta name="claude:search"[^>]*>\n?/, "claude:search");
const s = html.indexOf('<script type="module">'), e = html.indexOf("</script>", s);
if (s < 0 || e < 0) throw new Error("make-html: loader script not found");
html = html.slice(0, s) + '<script type="module" src="./src/view.js"></script>' + html.slice(e + "</script>".length);
html = html.replace(/href="#(kekka|chizu|about)"/g, 'href="#" data-href="$1"');
fs.writeFileSync(path.join(HERE, "mcp-app.html"), html);
console.log("mcp-app.html", html.length, "chars");
