// Secret lookup: process env first, then a fresh read of the project .env,
// so keys saved through the UI work without restarting the sidecar.

import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const HERE = path.dirname(fileURLToPath(import.meta.url));
const DOTENV = path.join(HERE, "..", ".env");

function readDotEnv() {
  const out = {};
  let raw = "";
  try {
    raw = fs.readFileSync(DOTENV, "utf8");
  } catch {
    return out;
  }
  for (const line of raw.split(/\r?\n/)) {
    const m = line.match(/^\s*([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*)\s*$/);
    if (!m) continue;
    let v = m[2];
    if ((v.startsWith('"') && v.endsWith('"')) || (v.startsWith("'") && v.endsWith("'"))) {
      v = v.slice(1, -1);
    }
    out[m[1]] = v;
  }
  return out;
}

export function envValue(name) {
  const live = process.env[name];
  if (live) return live;
  return readDotEnv()[name] || "";
}
