// node --test test/  (from agent-runtime/)
import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";

const HERE = path.dirname(fileURLToPath(import.meta.url));
const tmp = fs.mkdtempSync(path.join(os.tmpdir(), "bridge-test-"));
fs.writeFileSync(path.join(tmp, "mcp.json"), JSON.stringify({
  servers: [{
    name: "fake",
    transport: "stdio",
    command: process.execPath,
    args: [path.join(HERE, "fake-server.mjs")],
  }],
}));
process.env.PI_MCP_FILE = path.join(tmp, "mcp.json");
process.env.PI_STATE_DIR = path.join(tmp, "state");

const bridge = await import("../mcp-bridge.mjs");

test("needsConfirmation: reads run, writes and unknown verbs ask", () => {
  const e = {};
  assert.equal(bridge.needsConfirmation(e, { name: "list_events" }), false);
  assert.equal(bridge.needsConfirmation(e, { name: "get_event" }), false);
  assert.equal(bridge.needsConfirmation(e, { name: "create_event" }), true);
  assert.equal(bridge.needsConfirmation(e, { name: "delete_event" }), true);
  assert.equal(bridge.needsConfirmation(e, { name: "frobnicate" }), true);
  assert.equal(bridge.needsConfirmation(e, { name: "frobnicate", annotations: { readOnlyHint: true } }), false);
  assert.equal(bridge.needsConfirmation(e, { name: "list_x", annotations: { destructiveHint: true } }), true);
  assert.equal(bridge.needsConfirmation({ readOnlyTools: ["send_probe"] }, { name: "send_probe" }), false);
  assert.equal(bridge.needsConfirmation({ destructiveTools: ["get_x"] }, { name: "get_x" }), true);
});

test("capTools keeps base tools and trims MCP tools to the cap", () => {
  const base = Array.from({ length: 5 }, (_, i) => ({ name: `b${i}` }));
  const mcp = Array.from({ length: 40 }, (_, i) => ({ name: `m${i}` }));
  const out = bridge.capTools(base, mcp);
  assert.equal(out.length, bridge.MAX_SESSION_TOOLS);
  assert.deepEqual(out.slice(0, 5), base);
});

test("end to end: schemas reach the model, writes wait for approval", async () => {
  const snap = await bridge.reloadRegistry();
  assert.equal(snap.servers[0].status, "up", snap.servers[0].error);
  assert.deepEqual(snap.servers[0].confirmTools, ["create_item"]);

  const tools = bridge.mcpCustomTools("chat-1");
  const create = tools.find((t) => t.name === "mcp_fake_create_item");
  const list = tools.find((t) => t.name === "mcp_fake_list_items");
  // The real input schema is passed through (was dropped before).
  assert.equal(create.parameters.properties.title.type, "string");

  // Read tool runs immediately.
  const listed = await list.execute("1", {});
  assert.equal(listed.content[0].text, "alpha");

  // Write tool is parked, not run.
  const parked = await create.execute("2", { title: "beta" });
  assert.match(parked.content[0].text, /NOT DONE YET/);
  assert.equal((await list.execute("3", {})).content[0].text, "alpha");
  const pending = bridge.pendingFor("chat-1");
  assert.ok(pending);
  assert.match(pending.summary, /title: beta/);
  assert.equal(bridge.pendingFor("chat-2"), null);

  // Survives a "restart": pending is on disk.
  assert.ok(fs.existsSync(path.join(tmp, "state", "pending.json")));

  // "no" drops it without running.
  const cancelled = await bridge.resolvePending("chat-1", false);
  assert.equal(cancelled.status, "cancelled");
  assert.equal((await list.execute("4", {})).content[0].text, "alpha");

  // Ask again, then "yes" runs exactly the parked call.
  await create.execute("5", { title: "gamma" });
  const done = await bridge.resolvePending("chat-1", true);
  assert.equal(done.status, "done");
  assert.match(done.result, /created gamma/);
  assert.equal((await list.execute("6", {})).content[0].text, "alpha,gamma");
  assert.equal(bridge.pendingFor("chat-1"), null);

  await bridge.reloadRegistry(); // reconnect closes the old client
  fs.writeFileSync(path.join(tmp, "mcp.json"), JSON.stringify({ servers: [] }));
  await bridge.reloadRegistry();
});
