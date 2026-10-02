// Login-link flow against a local OAuth-protected MCP server (no real accounts).
import test, { after } from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { startFakeOAuthServer } from "./fake-oauth-server.mjs";

const tmp = fs.mkdtempSync(path.join(os.tmpdir(), "oauth-test-"));
process.env.PI_MCP_FILE = path.join(tmp, "mcp.json");
process.env.PI_STATE_DIR = path.join(tmp, "state");
process.env.PI_TOKENS_DIR = path.join(tmp, "tokens");
process.env.PUBLIC_BACKEND_URL = "http://localhost:8000";

// --- fake service: OAuth server + protected MCP endpoint on one port ---
const { server, mcpUrl } = await startFakeOAuthServer();

fs.writeFileSync(process.env.PI_MCP_FILE, JSON.stringify({
  servers: [{ name: "demo", transport: "http", url: mcpUrl.href, auth: "oauth", oauth: {} }],
}));

const bridge = await import("../mcp-bridge.mjs");

after(async () => {
  fs.writeFileSync(process.env.PI_MCP_FILE, JSON.stringify({ servers: [] }));
  await bridge.reloadRegistry();
  server.closeAllConnections?.();
  server.close();
});

async function approveInBrowser(authUrl) {
  // The demo server "logs the user in" and redirects to our callback.
  const res = await fetch(authUrl, { redirect: "manual" });
  assert.equal(res.status, 302);
  const loc = new URL(res.headers.get("location"));
  assert.equal(`${loc.origin}${loc.pathname}`, "http://localhost:8000/connect/callback");
  return { code: loc.searchParams.get("code"), state: loc.searchParams.get("state") };
}

test("first connect returns a login link instead of failing", async () => {
  const snap = await bridge.reloadRegistry();
  const rec = snap.servers[0];
  assert.equal(rec.status, "needs_auth");
  assert.match(rec.authUrl, /^http:\/\/localhost:\d+\/authorize\?/);
  assert.match(new URL(rec.authUrl).searchParams.get("state"), /^demo\./);
});

test("a forged state is rejected", async () => {
  const snap = await bridge.reloadRegistry();
  const { code } = await approveInBrowser(snap.servers[0].authUrl);
  await assert.rejects(bridge.finishAuth("demo", code, "demo.forged"), /state mismatch/);
});

test("approving the link connects the service and tools appear", async () => {
  const snap = await bridge.reloadRegistry();
  const { code, state } = await approveInBrowser(snap.servers[0].authUrl);
  const after = await bridge.finishAuth("demo", code, state);
  const rec = after.servers[0];
  assert.equal(rec.status, "up", rec.error);
  assert.deepEqual(rec.tools, ["list_notes"]);
  const tool = bridge.mcpCustomTools("c").find((t) => t.name === "mcp_demo_list_notes");
  assert.equal((await tool.execute("1", {})).content[0].text, "note-1");

  // Tokens are saved privately and reused: a restart reconnects without a new login.
  const tokenFile = path.join(tmp, "tokens", "demo.json");
  assert.equal(fs.statSync(tokenFile).mode & 0o777, 0o600);
  const again = await bridge.reloadRegistry();
  assert.equal(again.servers[0].status, "up");

  // Disconnect forgets the login.
  bridge.forgetConnector("demo");
  assert.equal(fs.existsSync(tokenFile), false);
});
