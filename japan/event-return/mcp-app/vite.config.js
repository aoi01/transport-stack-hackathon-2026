// Bundle the view and its data into one HTML file, as in the official quickstart (vite-plugin-singlefile).
import { defineConfig } from "vite";
import { viteSingleFile } from "vite-plugin-singlefile";

export default defineConfig({
  plugins: [viteSingleFile()],
  build: { outDir: "dist", emptyOutDir: false, rollupOptions: { input: process.env.INPUT } },
});
