// OAuth-protected MCP server for tests and local demos.
// node test/fake-oauth-server.mjs <port>  -> http://localhost:<port>/mcp
import express from "express";
import { McpServer } from "@modelcontextprotocol/sdk/server/mcp.js";
import { StreamableHTTPServerTransport } from "@modelcontextprotocol/sdk/server/streamableHttp.js";
import { mcpAuthRouter, getOAuthProtectedResourceMetadataUrl } from "@modelcontextprotocol/sdk/server/auth/router.js";
import { requireBearerAuth } from "@modelcontextprotocol/sdk/server/auth/middleware/bearerAuth.js";
import { DemoInMemoryAuthProvider } from "@modelcontextprotocol/sdk/examples/server/demoInMemoryOAuthProvider.js";

export async function startFakeOAuthServer(port = 0) {
  const app = express();
  app.use(express.json());
  const server = await new Promise((resolve) => {
    const s = app.listen(port, () => resolve(s));
  });
  const base = `http://localhost:${server.address().port}`;
  const mcpUrl = new URL(`${base}/mcp`);
  const provider = new DemoInMemoryAuthProvider();
  app.use(mcpAuthRouter({ provider, issuerUrl: new URL(base), resourceServerUrl: mcpUrl, scopesSupported: ["mcp:tools"] }));
  const auth = requireBearerAuth({ verifier: provider, resourceMetadataUrl: getOAuthProtectedResourceMetadataUrl(mcpUrl) });
  app.post("/mcp", auth, async (req, res) => {
    const mcp = new McpServer({ name: "demo", version: "1.0.0" });
    mcp.tool("list_notes", "List notes", {}, async () => ({ content: [{ type: "text", text: "note-1" }] }));
    const transport = new StreamableHTTPServerTransport({ sessionIdGenerator: undefined });
    res.on("close", () => { transport.close(); mcp.close(); });
    await mcp.connect(transport);
    await transport.handleRequest(req, res, req.body);
  });
  return { server, mcpUrl };
}

if (process.argv[1] && import.meta.url.endsWith(process.argv[1].split("/").pop())) {
  const { mcpUrl } = await startFakeOAuthServer(Number(process.argv[2] || 0));
  console.log(`fake OAuth MCP server at ${mcpUrl.href}`);
}
