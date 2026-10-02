// Pi agent sidecar for the voice-assistant (OpenClaw embedding pattern).
//
// Python stays the brain (RAG, STT/TTS, memory, login-aware downloads).
// This Node process only runs the pi tool loop: the model reasons here and
// calls back into FastAPI over HTTP through custom tools.
//
// Self-configuring: model + provider resolve from GROQ_API_KEY / PI_MODEL
// env, falling back to the first tool-capable Groq model in the registry.

import http from "node:http";
import {
  AuthStorage,
  ModelRegistry,
  SessionManager,
  createAgentSession,
} from "@mariozechner/pi-coding-agent";
import {
  reloadRegistry,
  snapshot as mcpSnapshot,
  mcpCustomTools,
  capTools,
  finishAuth,
  forgetConnector,
  pendingFor,
  resolvePending,
} from "./mcp-bridge.mjs";

const PORT = Number(process.env.PI_SIDECAR_PORT || 8001);
const BACKEND = (process.env.BACKEND_URL || "http://localhost:8000").replace(/\/$/, "");
const TIMEOUT_MS = Number(process.env.PI_RUN_TIMEOUT_MS || 120000);

const SESSIONS = new Map(); // chat_id -> { session, unsub }
let MODEL = null;

const authStorage = AuthStorage.inMemory();
if (process.env.GROQ_API_KEY) {
  authStorage.setRuntimeApiKey("groq", process.env.GROQ_API_KEY);
}
const modelRegistry = ModelRegistry.create(authStorage);
const sessionManager = SessionManager.inMemory();

async function postForm(path, fields) {
  const body = new URLSearchParams();
  for (const [k, v] of Object.entries(fields)) {
    if (v !== undefined && v !== null) body.append(k, String(v));
  }
  const res = await fetch(`${BACKEND}${path}`, { method: "POST", body });
  if (!res.ok) throw new Error(`${path} -> HTTP ${res.status}`);
  return res.json();
}

async function postJson(path, obj) {
  const res = await fetch(`${BACKEND}${path}`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(obj),
  });
  const out = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(out.detail || `${path} -> HTTP ${res.status}`);
  return out;
}

function toolResult(text) {
  return { content: [{ type: "text", text: String(text ?? "") }], details: {} };
}

function voiceTools(chatId) {
  return [
    {
      name: "rag_search",
      label: "Search documents",
      description:
        "Search the user's uploaded documents and indexed knowledge for an answer. Use for any question about their files, notes, or course material. Returns evidence text with sources.",
      parameters: {
        type: "object",
        properties: { query: { type: "string", description: "Search query" } },
        required: ["query"],
      },
      execute: async (_id, params) => {
        const out = await postForm("/agent/answer", {
          message: params.query,
          use_rag: true,
          use_web: false,
          chat_id: chatId,
        });
        const ctx = out.context || "No matching documents found.";
        return toolResult(`Sources: ${(out.sources || []).join("; ")}\n${ctx}`.slice(0, 6000));
      },
    },
    {
      name: "web_search",
      label: "Search the web",
      description:
        "Search the live internet for current facts, model papers, or anything missing from the documents. Returns snippets with links.",
      parameters: {
        type: "object",
        properties: { query: { type: "string", description: "Search query" } },
        required: ["query"],
      },
      execute: async (_id, params) => {
        const out = await postForm("/agent/answer", {
          message: params.query,
          use_rag: false,
          use_web: true,
          chat_id: chatId,
        });
        const ctx = out.context || "No web results.";
        return toolResult(`Sources: ${(out.sources || []).join("; ")}\n${ctx}`.slice(0, 6000));
      },
    },
    {
      name: "fetch_notes",
      label: "Download notes PDF",
      description:
        "Download a PDF from a direct link and index it into this chat. If the result says a login is needed, STOP and ask the user to paste a direct link or upload the file. Never ask for passwords.",
      parameters: {
        type: "object",
        properties: { url: { type: "string", description: "Direct PDF or page URL" } },
        required: ["url"],
      },
      execute: async (_id, params) => {
        const out = await postForm("/fetch-url", { url: params.url, chat_id: chatId });
        return toolResult(JSON.stringify(out).slice(0, 2000));
      },
    },
    {
      name: "manage_connector",
      label: "Manage MCP connectors",
      description:
        "Configure this assistant's MCP connectors (GitHub, Google Calendar, Notion, browser, ...). " +
        "action=list shows connected ones. action=add or remove only PREPARES the change and returns a " +
        "confirmation card: show that card to the user verbatim and tell them to reply 'yes' - never claim " +
        "it is installed. action=instructions replaces a connector's behaviour rules with `instructions` " +
        "(applies immediately). Never ask for tokens or passwords in chat.",
      parameters: {
        type: "object",
        properties: {
          action: { type: "string", enum: ["list", "add", "remove", "instructions"] },
          name: { type: "string", description: "Service or connector name, e.g. github" },
          instructions: { type: "string", description: "New rules (action=instructions only)" },
        },
        required: ["action"],
      },
      execute: async (_id, params) => {
        const out = await postForm("/agent/connector", { ...params, chat_id: chatId });
        return toolResult(out.card || out.message || JSON.stringify(out).slice(0, 3000));
      },
    },
    {
      name: "update_settings",
      label: "Change assistant settings",
      description:
        "Read or change live assistant settings. Call with no patch to read current values. Settable: " +
        "llm.model (a Groq model id), rag.candidate_k (4-100 retrieval candidates), rag.max_chunks " +
        "(1-20 evidence chunks per answer), web.results (1-10 web results). Example patch: " +
        '{"rag": {"max_chunks": 4}}. Report the new values back to the user.',
      parameters: {
        type: "object",
        properties: { patch: { type: "object", description: "Partial settings to apply" } },
      },
      execute: async (_id, params) => {
        if (!params.patch || !Object.keys(params.patch).length) {
          const res = await fetch(`${BACKEND}/agent/config`);
          const cfg = await res.json();
          delete cfg.sidecar;
          return toolResult(JSON.stringify(cfg));
        }
        try {
          const out = await postJson("/agent/config", params.patch);
          return toolResult(`Applied. Current settings: ${JSON.stringify(out.config)}`);
        } catch (e) {
          return toolResult(`Rejected: ${e.message}`);
        }
      },
    },
  ];
}

const PERSONA = `You are the voice-assistant's agent. Answer briefly and directly.
TOOL RULE (mandatory): for ANY factual question about course material, documents, notes, definitions, or processes, you MUST call rag_search FIRST and ground your answer in its evidence - never answer from memory when documents may cover it. Use web_search only for current events or things missing from documents. Use fetch_notes when the user asks to download notes/papers and gives a link. If a tool says a login is needed, stop and ask the user for a direct link or an upload - never ask for passwords. Cite document sources when given.
CONNECTED SERVICES: tools named mcp_<service>_<tool> act on the user's connected accounts (calendar, email, repos...). Use them for requests about those services. Fill every required parameter; resolve relative dates ("tomorrow 4pm") against the current date/time given in the message. If a tool result says it is waiting for approval, stop and tell the user what will happen - never say it is done.
SELF-CONFIG: when the user asks to connect, disconnect or change how a service behaves, use manage_connector; when they ask to change the model, answer length/detail, retrieval depth or web results, use update_settings. For connector add/remove, show the returned card and wait for their "yes".`;

function pickModel() {
  const wanted = process.env.PI_MODEL || "";
  if (wanted) {
    const [provider, ...rest] = wanted.split("/");
    const found = modelRegistry.find(provider, rest.join("/") || wanted);
    if (found) return found;
  }
  const groqModels = modelRegistry.getAvailable().filter((m) => m.provider === "groq");
  if (groqModels.length) return groqModels[0];
  const any = modelRegistry.getAvailable();
  if (any.length) return any[0];
  throw new Error("No usable pi model (set GROQ_API_KEY / PI_MODEL)");
}

async function getSession(chatId) {
  const hit = SESSIONS.get(chatId);
  if (hit) return hit.session;
  // MCP tools are resolved at session creation; adding a connector
  // requires evicting the cached session (POST /reload does this).
  const tools = capTools(voiceTools(chatId), mcpCustomTools(chatId));
  const { session } = await createAgentSession({
    cwd: process.cwd(),
    authStorage,
    modelRegistry,
    sessionManager,
    model: MODEL,
    thinkingLevel: "low",
    noTools: "builtin", // deny read/bash/edit/write; only our tools run
    customTools: tools,
  });
  try {
    session.agent.state.systemPrompt = `${session.agent.state.systemPrompt || ""}\n\n${PERSONA}`;
  } catch {
    await session.prompt(`${PERSONA}\n\nReply with exactly: OK`);
  }
  SESSIONS.set(chatId, { session });
  // Bound memory: forget oldest chats beyond 50 live sessions.
  if (SESSIONS.size > 50) {
    const oldest = SESSIONS.keys().next().value;
    if (oldest !== chatId) SESSIONS.delete(oldest);
  }
  return session;
}

function textOf(messages) {
  let out = "";
  for (const m of messages || []) {
    if (m.role !== "assistant") continue;
    const c = m.content;
    if (typeof c === "string") out += c;
    else if (Array.isArray(c)) {
      for (const b of c) if (b && b.type === "text" && b.text) out += b.text;
    }
  }
  return out.trim();
}

function runOnce(session, message, { nudge = true } = {}) {
  return new Promise((resolve, reject) => {
    const toolsUsed = [];
    const timer = setTimeout(() => reject(new Error("pi run timed out")), TIMEOUT_MS);
    // Per-turn nudge: gpt-oss answers from memory unless reminded to use tools.
    const now = new Date().toString();
    const nudged = nudge
      ? `${message}\n\n[Now: ${now}. Always call rag_search first for factual/document questions.]`
      : message;
    const unsub = session.subscribe((ev) => {
      try {
        if (ev.type === "tool_execution_start") toolsUsed.push(ev.toolName);
        if (ev.type === "agent_end") {
          clearTimeout(timer);
          unsub();
          resolve({ text: textOf(ev.messages), tools_used: [...new Set(toolsUsed)] });
        }
      } catch (e) {
        clearTimeout(timer);
        try { unsub(); } catch {}
        reject(e);
      }
    });
    session.prompt(nudged).catch((e) => {
      clearTimeout(timer);
      try { unsub(); } catch {}
      reject(e);
    });
  });
}

function readJson(req) {
  return new Promise((resolve, reject) => {
    let data = "";
    req.on("data", (c) => { data += c; if (data.length > 200000) req.destroy(); });
    req.on("end", () => {
      try { resolve(data ? JSON.parse(data) : {}); }
      catch (e) { reject(e); }
    });
    req.on("error", reject);
  });
}

const server = http.createServer(async (req, res) => {
  const send = (code, obj) => {
    res.writeHead(code, { "Content-Type": "application/json" });
    res.end(JSON.stringify(obj));
  };
  try {
    if (req.method === "GET" && req.url === "/health") {
      const mcp = mcpSnapshot();
      return send(200, {
        status: "ok",
        model: MODEL ? `${MODEL.provider}/${MODEL.id}` : null,
        sessions: SESSIONS.size,
        mcp: {
          servers: mcp.servers.map((s) => ({ name: s.name, status: s.status })),
        },
      });
    }
    if (req.method === "GET" && req.url === "/config") {
      return send(200, {
        model: MODEL ? `${MODEL.provider}/${MODEL.id}` : null,
        sessions: SESSIONS.size,
        mcp: mcpSnapshot(),
      });
    }
    if (req.method === "POST" && req.url === "/reload") {
      // Reconnect MCP servers AND evict cached pi sessions so new tools
      // take effect on the next turn (tools bind at session creation).
      const mcp = await reloadRegistry();
      SESSIONS.clear();
      return send(200, { status: "ok", sessions: 0, mcp });
    }
    if (req.method === "POST" && req.url === "/run") {
      const body = await readJson(req);
      if (!body.message) return send(400, { error: "message required" });
      const chatId = body.chat_id || "default";
      const session = await getSession(chatId);
      const before = pendingFor(chatId)?.id || null;
      const out = await runOnce(session, body.message);
      // A data-changing call was parked: the reply is the approval question,
      // never the model's own wording (it might claim the action is done).
      const pending = pendingFor(chatId);
      if (pending && pending.id !== before) {
        out.confirmation = { id: pending.id, summary: pending.summary };
      }
      return send(200, out);
    }
    if (req.method === "GET" && req.url.startsWith("/pending")) {
      const chatId = new URL(req.url, "http://x").searchParams.get("chat_id") || "default";
      const p = pendingFor(chatId);
      return send(200, { pending: p ? { id: p.id, summary: p.summary } : null });
    }
    if (req.method === "POST" && req.url === "/confirm") {
      const body = await readJson(req);
      const chatId = body.chat_id || "default";
      const outcome = await resolvePending(chatId, Boolean(body.approve));
      if (outcome.status === "none") return send(200, { status: "none", text: "There is nothing waiting for approval." });
      if (outcome.status === "cancelled") {
        return send(200, { status: "cancelled", text: "Okay, cancelled. Nothing was changed." });
      }
      // Let the agent phrase the real outcome briefly; fall back to raw text.
      let text = outcome.status === "done" ? `Done. ${outcome.result}` : `That failed: ${outcome.result}`;
      try {
        const session = await getSession(chatId);
        const said = await runOnce(
          session,
          `[The user approved: ${outcome.item.summary}\nIt has now ${outcome.status === "done" ? "run" : "FAILED"}. Result:\n${outcome.result}\nTell the user the outcome in one or two short sentences. Do not call any tools.]`,
          { nudge: false }
        );
        if (said.text) text = said.text;
      } catch {}
      return send(200, { status: outcome.status, text, tool: `${outcome.item.server}/${outcome.item.tool}` });
    }
    if (req.method === "POST" && req.url === "/auth/finish") {
      const body = await readJson(req);
      const mcp = await finishAuth(body.name, body.code, body.state);
      SESSIONS.clear();
      return send(200, { status: "ok", mcp });
    }
    if (req.method === "POST" && req.url === "/forget") {
      const body = await readJson(req);
      if (body.name) forgetConnector(body.name);
      return send(200, { status: "ok" });
    }
    if (req.method === "POST" && req.url === "/reset") {
      const body = await readJson(req).catch(() => ({}));
      if (body.chat_id) SESSIONS.delete(body.chat_id);
      else SESSIONS.clear();
      return send(200, { status: "ok" });
    }
    return send(404, { error: "not found" });
  } catch (e) {
    return send(500, { error: String(e && e.message || e) });
  }
});

MODEL = pickModel();
console.log(`[pi-sidecar] model=${MODEL.provider}/${MODEL.id} backend=${BACKEND}`);
const boot = (async () => {
  const mcp = await reloadRegistry();
  const up = mcp.servers.filter((s) => s.status === "up").length;
  console.log(`[pi-sidecar] mcp: ${up}/${mcp.servers.length} servers up`);
})().catch((e) => console.warn("[pi-sidecar] mcp boot failed:", e.message));
// Loopback only: /run, /confirm and /auth/finish act on the user's accounts,
// so nothing else on the network may reach them.
const HOST = process.env.PI_SIDECAR_HOST || "127.0.0.1";
server.listen(PORT, HOST, () => console.log(`[pi-sidecar] listening on ${HOST}:${PORT}`));
