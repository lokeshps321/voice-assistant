// File-backed OAuth client provider for remote MCP servers.
//
// One JSON file per connector in tokens/ (gitignored, mode 0600) holds the
// client registration, tokens, PKCE verifier and discovery state. The SDK
// drives the flow; when the user must log in, redirectToAuthorization()
// records the URL so the backend can hand the user a "Connect" link.

import crypto from "node:crypto";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { envValue } from "./env.mjs";

const HERE = path.dirname(fileURLToPath(import.meta.url));
const TOKENS_DIR = path.resolve(HERE, process.env.PI_TOKENS_DIR || "tokens");

export function callbackUrl() {
  const base = (process.env.PUBLIC_BACKEND_URL || process.env.BACKEND_URL || "http://localhost:8000")
    .replace(/\/$/, "");
  return `${base}/connect/callback`;
}

function safeName(name) {
  return String(name).replace(/[^a-zA-Z0-9_-]/g, "_");
}

export class FileOAuthProvider {
  /**
   * @param {string} name connector name
   * @param {object} oauth entry.oauth from mcp.json:
   *   { scope?, clientIdEnv?, clientSecretEnv? }  (pre-registered client)
   *   or {} for dynamic client registration.
   */
  constructor(name, oauth = {}) {
    this.name = name;
    this.oauth = oauth || {};
    this.file = path.join(TOKENS_DIR, `${safeName(name)}.json`);
    this.authUrl = null;
  }

  _read() {
    try {
      return JSON.parse(fs.readFileSync(this.file, "utf8"));
    } catch {
      return {};
    }
  }

  _write(patch) {
    fs.mkdirSync(TOKENS_DIR, { recursive: true, mode: 0o700 });
    const data = { ...this._read(), ...patch };
    const tmp = `${this.file}.tmp`;
    fs.writeFileSync(tmp, JSON.stringify(data, null, 1), { mode: 0o600 });
    fs.renameSync(tmp, this.file);
  }

  get redirectUrl() {
    return callbackUrl();
  }

  get clientMetadata() {
    const meta = {
      client_name: "Voice Assistant",
      redirect_uris: [callbackUrl()],
      grant_types: ["authorization_code", "refresh_token"],
      response_types: ["code"],
      token_endpoint_auth_method: this.oauth.clientSecretEnv ? "client_secret_post" : "none",
    };
    if (this.oauth.scope) meta.scope = this.oauth.scope;
    return meta;
  }

  state() {
    // Connector name travels in state so the shared callback knows who it is for.
    const value = `${safeName(this.name)}.${crypto.randomBytes(16).toString("hex")}`;
    this._write({ state: value });
    return value;
  }

  expectedState() {
    return this._read().state || null;
  }

  clientInformation() {
    if (this.oauth.clientIdEnv) {
      const clientId = envValue(this.oauth.clientIdEnv);
      if (!clientId) return undefined;
      const info = { client_id: clientId };
      const secret = this.oauth.clientSecretEnv ? envValue(this.oauth.clientSecretEnv) : "";
      if (secret) info.client_secret = secret;
      return info;
    }
    return this._read().client;
  }

  saveClientInformation(info) {
    if (!this.oauth.clientIdEnv) this._write({ client: info });
  }

  tokens() {
    return this._read().tokens;
  }

  saveTokens(tokens) {
    this._write({ tokens });
  }

  redirectToAuthorization(url) {
    this.authUrl = url.toString();
  }

  saveCodeVerifier(verifier) {
    this._write({ verifier });
  }

  codeVerifier() {
    const v = this._read().verifier;
    if (!v) throw new Error("no PKCE verifier saved");
    return v;
  }

  saveDiscoveryState(discovery) {
    this._write({ discovery });
  }

  discoveryState() {
    return this._read().discovery;
  }

  invalidateCredentials(scope) {
    const data = this._read();
    if (scope === "all") {
      try { fs.unlinkSync(this.file); } catch {}
      return;
    }
    if (scope === "client") delete data.client;
    if (scope === "tokens") delete data.tokens;
    if (scope === "verifier") delete data.verifier;
    if (scope === "discovery") delete data.discovery;
    fs.mkdirSync(TOKENS_DIR, { recursive: true, mode: 0o700 });
    fs.writeFileSync(this.file, JSON.stringify(data, null, 1), { mode: 0o600 });
  }
}

export function forgetTokens(name) {
  try { fs.unlinkSync(path.join(TOKENS_DIR, `${safeName(name)}.json`)); } catch {}
}
