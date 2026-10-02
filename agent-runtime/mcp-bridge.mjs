// MCP bridge: connects the pi tool loop to any MCP server.
//
// Reads mcp.json entries:
//   { name, transport: "stdio"|"http", command, args, url, headers,
//     version, env: { SERVER_VAR: "$PROCESS_ENV" },
//     allowTools[], destructiveTools[], instructions }
// Secrets live in process env; mcp.json only names them.
// Exposes each allowed remote tool as a pi customTool named mcp_<server>_<tool>.

import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { Client } from "@modelcontextprotocol/sdk/client/index.js";
import { StdioClientTransport } from "@modelcontextprotocol/sdk/client/stdio.js";
import { StreamableHTTPClientTransport } from "@modelcontextprotocol/sdk/client/streamableHttp.js";

const HERE = path.dirname(fileURLToPath(import.meta.url));
const REGISTRY = path.join(HERE, process.env.PI_MCP_FILE || "mcp.json");

export const MAX_SESSION_TOOLS = 25;
const CALL_TIMEOUT_MS = Number(process.env.PI_MCP_CALL_TIMEOUT_MS || 60000);
const CONNECT_TIMEOUT_MS = Number(process.env.PI_MCP_CONNECT_TIMEOUT_MS || 30000);

const state = { servers: [] }; // { entry, client, tools, status, error }

function resolveEnv(mapping = {}) {
  const out = {};
  for (const [k, v] of Object.entries(mapping)) {
    if (typeof v === "string" && v.startsWith("$")) {
      const val = process.env[v.slice(1)];
      if (val === undefined) throw new Error(`missing env ${v} for MCP server`);
      out[k] = val;
    } else {
      out[k] = v;
    }
  }
  return out;
}

function loadRegistry() {
  try {
    const raw = fs.readFileSync(REGISTRY, "utf8");
    const data = JSON.parse(raw);
    return Array.isArray(data.servers) ? data.servers : [];
  } catch (e) {
    console.warn(`[mcp] cannot read registry (${e.message}); no MCP servers`);
    return [];
  }
}

async function withTimeout(promise, ms, label) {
  let timer;
  const timeout = new Promise((_, reject) => {
    timer = setTimeout(() => reject(new Error(`${label} timed out after ${ms}ms`)), ms);
  });
  try {
    return await Promise.race([promise, timeout]);
  } finally {
    clearTimeout(timer);
  }
}

async function connectEntry(entry) {
  const env = resolveEnv(entry.env);
  let transport;
  if (entry.transport === "http") {
    if (!entry.url) throw new Error(`server "${entry.name}" missing url`);
    const headers = {};
    for (const [k, v] of Object.entries(entry.headers || {})) {
      headers[k] = typeof v === "string" && v.startsWith("$") ? process.env[v.slice(1)] ?? "" : v;
    }
    transport = new StreamableHTTPClientTransport(new URL(entry.url), {
      requestInit: { headers },
    });
  } else if (entry.transport === "stdio") {
    if (!entry.command) throw new Error(`server "${entry.name}" missing command`);
    transport = new StdioClientTransport({
      command: entry.command,
      args: entry.args || [],
      env: { ...process.env, ...env },
      stderr: "ignore",
    });
  } else {
    throw new Error(`server "${entry.name}": unknown transport "${entry.transport}"`);
  }
  const client = new Client({ name: "voice-assistant-pi", version: "1.0.0" });
  await withTimeout(client.connect(transport), CONNECT_TIMEOUT_MS, `connect ${entry.name}`);
  const listed = await withTimeout(client.listTools(), CONNECT_TIMEOUT_MS, `listTools ${entry.name}`);
  const all = listed.tools || [];
  const allow = entry.allowTools && entry.allowTools.length
    ? all.filter((t) => entry.allowTools.includes(t.name))
    : all;
  return { client, transport, tools: allow, totalRemote: all.length };
}

function toText(result) {
  const parts = [];
  for (const block of result.content || []) {
    if (block.type === "text" && block.text) parts.push(block.text);
    else if (block.type === "resource" && block.resource?.text) {
      parts.push(`[${block.resource.uri || "resource"}]\n${block.resource.text}`);
    }
  }
  return parts.join("\n").slice(0, 6000) || "(empty result)";
}

/** (Re)connect every server in mcp.json. Returns status snapshot. */
export async function reloadRegistry() {
  for (const s of state.servers) {
    try { await s.client.close(); } catch {}
  }
  state.servers = [];
  for (const entry of loadRegistry()) {
    const rec = { name: entry.name, status: "down", error: null, tools: [], client: null, entry };
    try {
      const { client, tools, totalRemote } = await connectEntry(entry);
      rec.client = client;
      rec.status = "up";
      rec.tools = tools.map((t) => ({
        server: entry.name,
        name: t.name,
        description: t.description || "",
        destructive: (entry.destructiveTools || []).includes(t.name),
      }));
      rec.totalRemote = totalRemote;
      console.log(`[mcp] ${entry.name}: up (${rec.tools.length}/${totalRemote} tools)`);
    } catch (e) {
      rec.error = String(e.message || e);
      console.warn(`[mcp] ${entry.name}: down (${rec.error})`);
    }
    state.servers.push(rec);
  }
  return snapshot();
}

export function snapshot() {
  return {
    servers: state.servers.map((s) => ({
      name: s.name,
      transport: s.entry.transport,
      version: s.entry.version || null,
      status: s.status,
      error: s.error,
      tools: s.tools.map((t) => t.name),
      totalRemote: s.totalRemote ?? null,
      instructions: s.entry.instructions || null,
    })),
    toolCap: MAX_SESSION_TOOLS,
  };
}

/** pi customTools for every connected MCP tool within allowlists. */
export function mcpCustomTools() {
  const defs = [];
  for (const s of state.servers) {
    if (s.status !== "up" || !s.client) continue;
    const instructions = s.entry.instructions;
    for (const t of s.tools) {
      const serverName = s.name;
      const toolName = t.name;
      const toolDef = t;
      defs.push({
        name: `mcp_${serverName}_${toolName}`.replace(/[^a-zA-Z0-9_]/g, "_").slice(0, 64),
        label: `${serverName}: ${toolName}`,
        description:
          `${toolDef.description || toolName} (via MCP server "${serverName}")` +
          (instructions ? ` Server instructions: ${instructions}` : "") +
          (t.destructive ? " DESTRUCTIVE - confirm with the user before calling." : ""),
        parameters: toolDef.inputSchema || { type: "object", properties: {} },
        execute: async (_id, params) => {
          const result = await withTimeout(
            s.client.callTool({ name: toolName, arguments: params || {} }),
            CALL_TIMEOUT_MS,
            `tool ${serverName}/${toolName}`
          );
          const text = toText(result);
          return { content: [{ type: "text", text }], details: {} };
        },
      });
    }
  }
  return defs;
}

/** Enforce the per-session tool cap; returns { tools, error }. */
export function capTools(all) {
  if (all.length <= MAX_SESSION_TOOLS) return { tools: all, error: null };
  return {
    tools: all,
    error:
      `Refusing session with ${all.length} tools (cap ${MAX_SESSION_TOOLS}): ` +
      "narrow allowTools in mcp.json (e.g. GitHub X-MCP-Toolsets) and reload.",
  };
}
