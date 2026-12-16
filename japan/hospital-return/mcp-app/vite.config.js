// Bundles one HTML entry (INPUT) with its script, styles and data into a single file, as in the official quickstart
// (vite-plugin-singlefile). The web page is left unminified so that the published file stays readable.
import { defineConfig } from "vite";
import { viteSingleFile } from "vite-plugin-singlefile";

export default defineConfig({
  plugins: [viteSingleFile()],
  build: { outDir: "dist", emptyOutDir: false, minify: process.env.INPUT === "web.html" ? false : "esbuild", rollupOptions: { input: process.env.INPUT } },
});
