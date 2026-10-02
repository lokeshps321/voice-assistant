// MCP bridge: connects the pi tool loop to any MCP server.
//
// Reads mcp.json entries:
//   { name, transport: "stdio"|"http", command, args, url, headers,
//     auth: "oauth"?, oauth: { scope?, clientIdEnv?, clientSecretEnv? },
//     version, env: { SERVER_VAR: "$PROCESS_ENV" },
//     allowTools[], destructiveTools[], readOnlyTools[], instructions, topics }
// Secrets live in env / .env; mcp.json only names them. OAuth tokens live in
// tokens/<name>.json (see oauth.mjs).
// Exposes each allowed remote tool as a pi customTool named mcp_<server>_<tool>.
// Tools that change data never run from the model directly: the call is
// parked as a pending action and only runs after the user says yes.

import crypto from "node:crypto";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { Client } from "@modelcontextprotocol/sdk/client/index.js";
import { StdioClientTransport } from "@modelcontextprotocol/sdk/client/stdio.js";
import { StreamableHTTPClientTransport } from "@modelcontextprotocol/sdk/client/streamableHttp.js";
import { UnauthorizedError } from "@modelcontextprotocol/sdk/client/auth.js";
import { FileOAuthProvider, forgetTokens } from "./oauth.mjs";
import { envValue } from "./env.mjs";

const HERE = path.dirname(fileURLToPath(import.meta.url));
const REGISTRY = path.resolve(HERE, process.env.PI_MCP_FILE || "mcp.json");
const PENDING_FILE = path.resolve(HERE, process.env.PI_STATE_DIR || "state", "pending.json");

export const MAX_SESSION_TOOLS = 25;
const CALL_TIMEOUT_MS = Number(process.env.PI_MCP_CALL_TIMEOUT_MS || 60000);
const CONNECT_TIMEOUT_MS = Number(process.env.PI_MCP_CONNECT_TIMEOUT_MS || 30000);
const PENDING_TTL_MS = 10 * 60 * 1000;

const state = { servers: [] }; // { entry, client, tools, status, error, authUrl }
const authTransports = new Map(); // name -> transport awaiting finishAuth

function resolveEnv(mapping = {}) {
  const out = {};
  for (const [k, v] of Object.entries(mapping)) {
    if (typeof v === "string" && v.startsWith("$")) {
      const val = envValue(v.slice(1));
      if (!val) throw new Error(`missing env ${v} for MCP server`);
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

function httpTransport(entry) {
  if (!entry.url) throw new Error(`server "${entry.name}" missing url`);
  const headers = {};
  for (const [k, v] of Object.entries(entry.headers || {})) {
    headers[k] = typeof v === "string"
      ? v.replace(/\$([A-Z_][A-Z0-9_]*)/g, (_, n) => envValue(n))
      : v;
  }
  const opts = { requestInit: { headers } };
  let provider = null;
  if (entry.auth === "oauth") {
    provider = new FileOAuthProvider(entry.name, entry.oauth);
    opts.authProvider = provider;
  }
  return { transport: new StreamableHTTPClientTransport(new URL(entry.url), opts), provider };
}

async function connectEntry(entry) {
  const env = resolveEnv(entry.env);
  let transport;
  let provider = null;
  if (entry.transport === "http") {
    ({ transport, provider } = httpTransport(entry));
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
  try {
    await withTimeout(client.connect(transport), CONNECT_TIMEOUT_MS, `connect ${entry.name}`);
  } catch (e) {
    if (provider && (e instanceof UnauthorizedError || provider.authUrl)) {
      if (!provider.authUrl) throw new Error(`login rejected by ${entry.name}: ${e.message}`);
      authTransports.set(entry.name, { transport, provider });
      const err = new Error("login required");
      err.authUrl = provider.authUrl;
      throw err;
    }
    throw e;
  }
  const listed = await withTimeout(client.listTools(), CONNECT_TIMEOUT_MS, `listTools ${entry.name}`);
  const all = listed.tools || [];
  const allow = entry.allowTools && entry.allowTools.length
    ? all.filter((t) => entry.allowTools.includes(t.name))
    : all;
  return { client, transport, tools: allow, totalRemote: all.length };
}

const READ_VERBS = /^(get|list|search|read|find|query|fetch|view|describe|check|lookup|show|suggest|browser_snapshot|browser_take_screenshot|browser_wait_for)/i;
const WRITE_WORDS = /(create|update|delete|remove|send|post|write|insert|edit|modify|move|archive|cancel|publish|merge|close|reply|respond|invite|upload|patch|put|set_|add_|_add|_set|trash|share|transfer|pay|buy|book|submit)/i;

/** True when a tool may change data and therefore needs the user's yes. */
export function needsConfirmation(entry, tool) {
  const name = tool.name || "";
  if ((entry.destructiveTools || []).includes(name)) return true;
  if ((entry.readOnlyTools || []).includes(name)) return false;
  const ann = tool.annotations || {};
  if (ann.destructiveHint === true) return true;
  if (ann.readOnlyHint === true) return false;
  if (READ_VERBS.test(name) && !WRITE_WORDS.test(name)) return false;
  // Unknown verbs are treated as data-changing: asking once too often is
  // cheaper than an unwanted email, event or deletion.
  return true;
}

function toText(result) {
  const parts = [];
  for (const block of result.content || []) {
    if (block.type === "text" && block.text) parts.push(block.text);
    else if (block.type === "resource" && block.resource?.text) {
      parts.push(`[${block.resource.uri || "resource"}]\n${block.resource.text}`);
    }
  }
  const text = parts.join("\n").slice(0, 6000) || "(empty result)";
  return result.isError ? `ERROR: ${text}` : text;
}

/** (Re)connect every server in mcp.json. Returns status snapshot. */
export async function reloadRegistry() {
  for (const s of state.servers) {
    try { await s.client?.close(); } catch {}
  }
  state.servers = [];
  authTransports.clear();
  for (const entry of loadRegistry()) {
    const rec = { name: entry.name, status: "down", error: null, tools: [], client: null, entry, authUrl: null };
    try {
      const { client, tools, totalRemote } = await connectEntry(entry);
      rec.client = client;
      rec.status = "up";
      rec.tools = tools.map((t) => ({
        server: entry.name,
        name: t.name,
        description: t.description || "",
        inputSchema: t.inputSchema || { type: "object", properties: {} },
        confirm: needsConfirmation(entry, t),
      }));
      rec.totalRemote = totalRemote;
      console.log(`[mcp] ${entry.name}: up (${rec.tools.length}/${totalRemote} tools)`);
    } catch (e) {
      if (e.authUrl) {
        rec.status = "needs_auth";
        rec.authUrl = e.authUrl;
        console.log(`[mcp] ${entry.name}: waiting for user login`);
      } else {
        rec.error = String(e.message || e);
        console.warn(`[mcp] ${entry.name}: down (${rec.error})`);
      }
    }
    state.servers.push(rec);
  }
  return snapshot();
}

/** Complete an OAuth login from the shared callback, then reconnect. */
export async function finishAuth(name, code, stateParam) {
  const pending = authTransports.get(name);
  if (!pending) throw new Error(`no login in progress for "${name}"`);
  const expected = pending.provider.expectedState();
  if (!expected || expected !== stateParam) throw new Error("login state mismatch; start the connect again");
  await withTimeout(pending.transport.finishAuth(code), CONNECT_TIMEOUT_MS, `token exchange ${name}`);
  authTransports.delete(name);
  return reloadRegistry();
}

export function forgetConnector(name) {
  forgetTokens(name);
}

export function snapshot() {
  return {
    servers: state.servers.map((s) => ({
      name: s.name,
      transport: s.entry.transport,
      version: s.entry.version || null,
      status: s.status,
      error: s.error,
      authUrl: s.authUrl || null,
      tools: s.tools.map((t) => t.name),
      confirmTools: s.tools.filter((t) => t.confirm).map((t) => t.name),
      totalRemote: s.totalRemote ?? null,
      instructions: s.entry.instructions || null,
    })),
    toolCap: MAX_SESSION_TOOLS,
  };
}

// ---------- pending (confirmation-gated) actions, persisted to disk ----------

function readPending() {
  try {
    const all = JSON.parse(fs.readFileSync(PENDING_FILE, "utf8"));
    const now = Date.now();
    return Object.fromEntries(Object.entries(all).filter(([, p]) => now - p.created < PENDING_TTL_MS));
  } catch {
    return {};
  }
}

function writePending(all) {
  fs.mkdirSync(path.dirname(PENDING_FILE), { recursive: true });
  const tmp = `${PENDING_FILE}.tmp`;
  fs.writeFileSync(tmp, JSON.stringify(all, null, 1));
  fs.renameSync(tmp, PENDING_FILE);
}

function describeCall(server, tool, args) {
  const lines = Object.entries(args || {})
    .filter(([, v]) => v !== undefined && v !== null && v !== "")
    .slice(0, 12)
    .map(([k, v]) => `- ${k}: ${typeof v === "string" ? v : JSON.stringify(v)}`.slice(0, 200));
  return `${server} -> ${tool}${lines.length ? `\n${lines.join("\n")}` : ""}`;
}

function stagePending(chatId, server, tool, args) {
  const all = readPending();
  // One open question per chat: a newer request replaces the older one.
  for (const [id, p] of Object.entries(all)) if (p.chatId === chatId) delete all[id];
  const id = crypto.randomBytes(6).toString("hex");
  const item = { id, chatId, server, tool, args, summary: describeCall(server, tool, args), created: Date.now() };
  all[id] = item;
  writePending(all);
  return item;
}

export function pendingFor(chatId) {
  return Object.values(readPending()).find((p) => p.chatId === chatId) || null;
}

/** Run (approve=true) or drop the chat's pending action. */
export async function resolvePending(chatId, approve) {
  const all = readPending();
  const item = Object.values(all).find((p) => p.chatId === chatId);
  if (!item) return { status: "none" };
  delete all[item.id];
  writePending(all);
  if (!approve) return { status: "cancelled", item };
  const rec = state.servers.find((s) => s.name === item.server && s.status === "up");
  if (!rec) return { status: "error", item, result: `${item.server} is not connected right now.` };
  try {
    const result = await withTimeout(
      rec.client.callTool({ name: item.tool, arguments: item.args || {} }),
      CALL_TIMEOUT_MS,
      `tool ${item.server}/${item.tool}`
    );
    return { status: result.isError ? "error" : "done", item, result: toText(result) };
  } catch (e) {
    return { status: "error", item, result: String(e.message || e) };
  }
}

/** pi customTools for every connected MCP tool within allowlists. */
export function mcpCustomTools(chatId) {
  const defs = [];
  for (const s of state.servers) {
    if (s.status !== "up" || !s.client) continue;
    const instructions = s.entry.instructions;
    for (const t of s.tools) {
      const serverName = s.name;
      const toolName = t.name;
      defs.push({
        name: `mcp_${serverName}_${toolName}`.replace(/[^a-zA-Z0-9_]/g, "_").slice(0, 64),
        label: `${serverName}: ${toolName}`,
        description:
          `${t.description || toolName} (via connected service "${serverName}")` +
          (instructions ? ` Service rules: ${instructions}` : "") +
          (t.confirm ? " Changes data: the user will be asked to approve before it runs." : ""),
        parameters: t.inputSchema,
        execute: async (_id, params) => {
          if (t.confirm) {
            const item = stagePending(chatId, serverName, toolName, params || {});
            return {
              content: [{
                type: "text",
                text:
                  `NOT DONE YET - waiting for the user's approval (request ${item.id}).\n` +
                  `Planned action:\n${item.summary}\n` +
                  "Stop now and ask the user to reply yes or no. Do not call this tool again.",
              }],
              details: { pending: item.id },
            };
          }
          const result = await withTimeout(
            s.client.callTool({ name: toolName, arguments: params || {} }),
            CALL_TIMEOUT_MS,
            `tool ${serverName}/${toolName}`
          );
          return { content: [{ type: "text", text: toText(result) }], details: {} };
        },
      });
    }
  }
  return defs;
}

/** Enforce the per-session tool cap: keep base tools, trim MCP tools beyond it. */
export function capTools(base, mcp) {
  const room = Math.max(0, MAX_SESSION_TOOLS - base.length);
  if (mcp.length > room) {
    console.warn(`[mcp] ${mcp.length} MCP tools exceed the cap; using the first ${room}. Narrow allowTools in mcp.json.`);
  }
  return [...base, ...mcp.slice(0, room)];
}
