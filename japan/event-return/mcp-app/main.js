// Entry point: `node main.js --stdio` for Claude Desktop, otherwise Streamable HTTP on PORT (default 3002) at /mcp.
// Same structure as the official quickstart: https://github.com/modelcontextprotocol/ext-apps/blob/main/examples/quickstart/main.ts
import { createMcpExpressApp } from "@modelcontextprotocol/express";
import { NodeStreamableHTTPServerTransport } from "@modelcontextprotocol/node";
import { StdioServerTransport } from "@modelcontextprotocol/server/stdio";
import cors from "cors";
import { createServer } from "./server.js";

async function startStreamableHTTPServer() {
  const port = parseInt(process.env.PORT ?? "3002", 10);
  const app = createMcpExpressApp({ host: "0.0.0.0" });
  app.use(cors());
  app.all("/mcp", async (req, res) => {
    const server = createServer();
    const transport = new NodeStreamableHTTPServerTransport({ sessionIdGenerator: undefined });
    res.on("close", () => {
      transport.close().catch(() => {});
      server.close().catch(() => {});
    });
    try {
      await server.connect(transport);
      await transport.handleRequest(req, res, req.body);
    } catch (error) {
      console.error("MCP error:", error);
      if (!res.headersSent) res.status(500).json({ jsonrpc: "2.0", error: { code: -32603, message: "Internal server error" }, id: null });
    }
  });
  const httpServer = app.listen(port, (err) => {
    if (err) { console.error("Failed to start server:", err); process.exit(1); }
    console.log(`MCP server listening on http://localhost:${port}/mcp`);
  });
  const shutdown = () => httpServer.close(() => process.exit(0));
  process.on("SIGINT", shutdown);
  process.on("SIGTERM", shutdown);
}

if (process.argv.includes("--stdio")) {
  await createServer().connect(new StdioServerTransport());
} else {
  await startStreamableHTTPServer();
}
