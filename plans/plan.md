# Plan: "Type or say it → it connects → it does it" (voice + RAG + Pi agent + MCP)

> Status: BUILT (Steps 0–5) on branch `feat/agent-connect`, 2026-10-02. ESP32 is dropped.
> Differences from the draft: login tokens are stored in owner-only files (mode 600, gitignored)
> rather than encrypted; Google services need a one-time OAuth app registration (Google does not
> allow automatic registration) — the chat shows the steps and key boxes; "add"/"link" no longer
> trigger a connect, so "add a meeting to my calendar" is treated as a calendar action.
> Previous plans kept: `plan-field-copilot-old.md` (field copilot), `plan.md.bak` (self-connecting agent, Sep 10).

## 1. What the product is (functional)
One assistant you can **type or talk to**:
- **Ask** → answers from your uploaded documents (RAG) or the web, with sources.
- **Connect** → "connect Google Calendar" → it replies with a **Connect link** → you click,
  log in to Google, approve → done. Works the same for any service that offers an MCP server
  (Calendar, Gmail, GitHub, Notion, Slack, Drive, Jira…).
- **Do** → "add a meeting with Ravi tomorrow 4pm" → the Pi agent uses the connected service's
  tools, **shows what it will do and asks Yes/No** for anything that changes data, then does it
  and speaks the result.

## 2. Is it a real problem? Yes
- People lose ~1.8–2.5 hrs/day hunting for info and switching between apps (McKinsey/IDC).
- Hands-free/voice "do it for me" across apps is what paid products sell (AssemblyAI field
  agents, Circuitry.ai, Zapier/Claude-style connectors). Our edge: **free to run** (Groq free tier
  + local embeddings), **answers grounded in your own docs**, **voice in & out**, and
  **connect-anything via MCP** in one open-source app.

## 3. Where the project is today (verified)
- Working: voice in/out, RAG chat, web search, chats, Groq model auto-discovery.
- Built but **not wired in**: Pi agent sidecar (`agent-runtime/server.mjs`, `mcp-bridge.mjs`),
  connector logic (`modules/mcp_connect.py`), `modules/agent.py`, `agent_config.py`,
  `fetch_agent.py`.
- **Lost work**: the agent routes in `app.py` and matching changes to `rag.py`/`chats.py`/
  `app.js` were never committed and are gone from the working files (only stale `.pyc`
  caches from Sep 14 remain). Result today: chat never reaches the agent; the sidecar's tools
  call routes that return 404.
- "Connect anything" today = only 3 hard-coded entries (github, google-calendar, playwright)
  + official `@modelcontextprotocol/*` packages. No connect-link/OAuth flow. Google Calendar does
  **not** work end-to-end.
- Bugs: MCP tool input schemas are dropped (model sees `{}` params) —
  `mcp-bridge.mjs:454-459` vs `:504`; "destructive" is only a text hint, not enforced; pending
  confirmations live in memory only.

## 4. Build steps (in order)

### Step 0 — Protect work
- Commit current working tree on a branch first so nothing is lost again.

### Step 1 — Re-wire the agent into chat (restore what was lost)
- `app.py`: add routes the sidecar already calls: `/agent/answer`, `/agent/connector`,
  `/agent/config`, `/fetch-url`, `/secrets`, `/mcp/remove`; add `/agent/run` proxy.
- `/chat` routing: if `mcp_connect.wants_agent()` / `detect_service()` / a connected service is
  relevant → send to Pi sidecar (`PI_SIDECAR_URL`, `/run`); else current RAG/web path. If the
  sidecar is down → fall back to normal RAG answer (never fail the chat).
- `modules/rag.py`: restore `search(query, top_k, allowed_files=None, blocked_files=None)`.
- `modules/chats.py`: restore `ChatStore.attach_document`.
- Reuse: `modules/agent.py:answer()`, `mcp_connect.py` (`detect_service`, `resolve`,
  `confirm_card`, `stage`/`take_pending`, `install`), `agent_config.py` validation.
- Use the stale `.pyc` (names/strings) only as a reference for the original signatures.

### Step 2 — "Connect link" flow (the core feature)
- Sidecar (`agent-runtime/mcp-bridge.mjs`): use the MCP SDK's built-in OAuth client
  (authorization code + PKCE + dynamic client registration) for **remote MCP servers**.
  On first connect it returns an authorization URL instead of failing.
- Backend: `/connect/start` → returns the link; `/connect/callback` → receives the OAuth code,
  hands it to the sidecar, stores tokens in a local encrypted file per service
  (`agent-runtime/tokens/`, gitignored), reloads the server, verifies tools are listed.
- Chat reply: "Click to connect Google Calendar: <link>" → after callback the UI shows
  "Connected ✓ — 6 tools available" and voice says it.
- Catalog: widen `mcp_connect.CURATED` to a JSON catalog (`agent-runtime/catalog.json`) with
  remote URLs for popular services (Google Calendar/Gmail/Drive, GitHub, Notion, Slack,
  Linear, Jira) + keep MCP Registry lookup; also accept **"connect <any MCP URL>"** for anything
  not in the catalog.
- Google services: if no hosted Google MCP endpoint is usable, fall back to the local
  `@cocal/google-calendar-mcp` path with a one-time Google OAuth client JSON (setup wizard
  explains the 3 clicks). Noted honestly in the UI.

### Step 3 — Make tools actually usable by the model
- Fix schema bug: keep `inputSchema` in `reloadRegistry` (`mcp-bridge.mjs:454-459`).
- Tool cap stays (25); load only tools of services relevant to the request.

### Step 4 — Safety that is enforced, not just suggested
- Classify each tool: read-only vs. changes data (from MCP `annotations.readOnlyHint/
  destructiveHint`, else name heuristics: create/update/delete/send/post).
- Any data-changing call **pauses**: the sidecar returns a confirmation card ("Create event
  'Meeting with Ravi', Fri 4–5pm?"), the user says/clicks **Yes**, then it runs.
- Pending confirmations persisted per chat (small SQLite/JSON), survive restart, expire in 10 min.
- Keep timeouts (run 120s, tool 60s), output trimming, per-server allowlists.

### Step 5 — UI (`templates/index.html`, `static/js/app.js`)
- Connect card with link button + status; "Connected services" panel (list, disconnect).
- Confirmation card with Yes/No buttons (voice "yes"/"no" also works).
- "Tools used" line under agent answers.

### Step 6 — Later (not v1)
- Plan → approve → do multi-step tasks (`/agent/plan` from old plan), workflow profiles.

## 5. Safety rules (non-negotiable)
- Never connect, send, delete, create, or publish without explicit Yes.
- Tokens never in chat, logs, or git; stored locally only.
- Only HTTPS remote MCP servers or pinned npm packages; user sees exactly what is installed.

## 6. Verification
- Unit tests (new `tests/test_agent_flow.py`): routing (agent vs RAG), connect card, confirm/
  cancel, sidecar-down fallback, schema passthrough, destructive-call gate.
- End-to-end manual: start `./start.sh` → type "connect google calendar" → click link → approve
  → "what's on my calendar tomorrow" (read, no confirm) → "add meeting with Ravi tomorrow 4pm"
  (confirm card → Yes) → event visible in Google Calendar → same by voice.
- Regression: `test_rag_comprehensive.py`, voice in/out, web search.
