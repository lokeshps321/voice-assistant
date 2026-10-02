// Tiny stdio MCP server for tests: one read tool, one write tool.
import { McpServer } from "@modelcontextprotocol/sdk/server/mcp.js";
import { StdioServerTransport } from "@modelcontextprotocol/sdk/server/stdio.js";
import { z } from "zod";

const items = ["alpha"];
const server = new McpServer({ name: "fake", version: "1.0.0" });
server.tool("list_items", "List items", {}, async () => ({
  content: [{ type: "text", text: items.join(",") }],
}));
server.tool("create_item", "Create an item", { title: z.string() }, async ({ title }) => {
  items.push(title);
  return { content: [{ type: "text", text: `created ${title}; now ${items.join(",")}` }] };
});
await server.connect(new StdioServerTransport());
