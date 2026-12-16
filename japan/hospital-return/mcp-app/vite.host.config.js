// Builds the local test host (test/host.html) used by test/ui.cjs (npm run test:ui).
import { defineConfig } from "vite";
import path from "node:path";
export default defineConfig({ root: "test", build: { outDir: "../test-dist", emptyOutDir: true, rollupOptions: { input: path.resolve("test/host.html") } } });
