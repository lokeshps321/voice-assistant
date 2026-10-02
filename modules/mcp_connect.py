"""Self-connect layer: detect -> resolve -> (setup) -> install -> login link -> verify.

Resolver order: catalog (agent-runtime/catalog.json) -> any HTTPS MCP URL the
user types -> official MCP Registry (pinned @modelcontextprotocol/* packages)
-> unsupported.

Remote servers connect through a login link: clicking it and approving IS the
user's consent, and nothing runs on this machine. Local packages (npx) run
code here, so they still need an explicit "yes" first. Secrets are written to
.env through POST /secrets, never through chat history.
"""

import copy
import json
import logging
import os
import re
import time
from pathlib import Path
from urllib.parse import urlparse

import httpx

import config

logger = logging.getLogger(__name__)

RUNTIME_DIR = config.BASE_DIR / "agent-runtime"
# Same override the sidecar uses (absolute or relative to agent-runtime/).
REGISTRY_FILE = RUNTIME_DIR / os.getenv("PI_MCP_FILE", "mcp.json")
CATALOG_FILE = RUNTIME_DIR / "catalog.json"
PENDING_FILE = RUNTIME_DIR / "state" / "pending_connectors.json"
ENV_FILE = config.BASE_DIR / ".env"
REGISTRY_API = "https://registry.modelcontextprotocol.io/v0/servers"
PENDING_TTL_SECONDS = 600

CALLBACK_PATH = "/connect/callback"

CONNECT_RE = re.compile(
    # "add"/"link" are left out on purpose: "add a meeting to my calendar"
    # is a calendar action, not a request to connect the calendar.
    r"\b(connect|hook up|integrate)\b"
    r"(?:\s+(?:to|my|the|a|an|me|please|account|with|your|up))*"
    r"\s+([a-z][a-z0-9_.-]{1,40})",
    re.IGNORECASE,
)
DISCONNECT_RE = re.compile(
    r"\b(disconnect|unlink|remove|uninstall)\b(?:\s+(?:my|the|from|connector|account))*"
    r"\s+([a-z][a-z0-9 _.-]{1,40})",
    re.IGNORECASE,
)
URL_RE = re.compile(r"https?://[^\s<>\"']+")

GOOGLE_SETUP = (
    "Google needs a one-time app registration before the login link works:\n"
    "1. Open https://console.cloud.google.com/apis/credentials and create an "
    "**OAuth client ID** of type **Web application**.\n"
    "2. Add this **Authorized redirect URI**: `{callback}`\n"
    "3. Enable the APIs for the service (e.g. *Google Calendar API* and "
    "*Google Calendar MCP API*) in the same project.\n"
    "4. On the OAuth consent screen, add your Google account as a test user.\n"
    "5. Paste the client ID and secret in the key boxes below, then say "
    "\"connect {title}\" again.\n"
    "You only do this once - every Google service reuses the same keys."
)


# ---------------------------------------------------------------- catalog

def load_catalog() -> dict:
    try:
        return json.loads(CATALOG_FILE.read_text()).get("services", {})
    except Exception as exc:
        logger.warning("[mcp-connect] catalog unreadable: %s", exc)
        return {}


def detect_service(message: str):
    """Return a catalog key, an https URL, or a bare service name; None if no connect intent."""
    text = message or ""
    match = CONNECT_RE.search(text)
    if not match:
        return None
    url = URL_RE.search(text)
    if url:
        return url.group(0).rstrip(".,)")
    for key, svc in load_catalog().items():
        if re.search(svc.get("match", r"(?!)"), text, re.IGNORECASE):
            return key
    return match.group(2).lower().strip(".")


def detect_disconnect(message: str):
    match = DISCONNECT_RE.search(message or "")
    if not match:
        return None
    text = match.group(2)
    installed = installed_names()
    for key, svc in load_catalog().items():
        if key in installed and re.search(svc.get("match", r"(?!)"), text, re.IGNORECASE):
            return key
    for name in installed:
        if name.replace("-", " ") in text.lower() or name in text.lower():
            return name
    return None


# --------------------------------------------------------------- registry

def load_registry() -> dict:
    try:
        return json.loads(REGISTRY_FILE.read_text())
    except Exception:
        return {"servers": []}


def save_registry(data: dict) -> None:
    tmp = REGISTRY_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=1) + "\n")
    tmp.replace(REGISTRY_FILE)


def installed_names() -> set:
    return {s.get("name") for s in load_registry().get("servers", [])}


# ----------------------------------------------------------------- secrets

def _dotenv() -> dict:
    out = {}
    try:
        for line in ENV_FILE.read_text().splitlines():
            m = re.match(r"^\s*([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*)$", line)
            if m:
                out[m.group(1)] = m.group(2).strip().strip("'\"")
    except OSError:
        pass
    return out


def env_value(name: str) -> str:
    return os.environ.get(name) or _dotenv().get(name, "")


def allowed_secret_names() -> set:
    names = set()
    for svc in load_catalog().values():
        names.update(_required_env(svc))
    for srv in load_registry().get("servers", []):
        names.update(_entry_env_refs(srv))
    return names


def set_secret(name: str, value: str) -> None:
    """Write one key to .env (and the live process). Only connector keys allowed."""
    if name not in allowed_secret_names():
        raise ValueError(f"'{name}' is not a connector key")
    value = (value or "").strip()
    if not value or "\n" in value:
        raise ValueError("empty or multi-line value")
    lines = ENV_FILE.read_text().splitlines() if ENV_FILE.exists() else []
    out, done = [], False
    for line in lines:
        if re.match(rf"^\s*{re.escape(name)}\s*=", line):
            out.append(f"{name}={value}")
            done = True
        else:
            out.append(line)
    if not done:
        out.append(f"{name}={value}")
    tmp = ENV_FILE.with_suffix(".tmp")
    tmp.write_text("\n".join(out) + "\n")
    os.chmod(tmp, 0o600)
    tmp.replace(ENV_FILE)
    os.environ[name] = value


def _entry_env_refs(entry: dict) -> set:
    refs = set()
    blobs = [json.dumps(entry.get("env") or {}), json.dumps(entry.get("headers") or {})]
    for blob in blobs:
        refs.update(re.findall(r"\$([A-Z_][A-Z0-9_]*)", blob))
    oauth = entry.get("oauth") or {}
    for k in ("clientIdEnv", "clientSecretEnv"):
        if oauth.get(k):
            refs.add(oauth[k])
    return refs


def _required_env(svc: dict) -> list:
    names = list(svc.get("needs_env") or [])
    for ref in sorted(_entry_env_refs(svc.get("entry") or {})):
        if ref not in names:
            names.append(ref)
    return names


def missing_env(svc: dict) -> list:
    return [n for n in _required_env(svc) if not env_value(n)]


# ----------------------------------------------------------------- resolve

def _name_from_url(url: str) -> str:
    host = urlparse(url).hostname or "service"
    parts = [p for p in host.split(".") if p not in ("www", "mcp", "api", "com", "app", "dev", "io", "ai", "co", "net", "org")]
    return re.sub(r"[^a-z0-9-]", "-", (parts[0] if parts else host).lower())[:30] or "service"


def resolve(service: str) -> dict:
    """Resolve a request to {status, key, title, entry, svc} or an unsupported report."""
    key = (service or "").strip()
    catalog = load_catalog()
    if key in catalog:
        svc = catalog[key]
        entry = copy.deepcopy(svc["entry"])
        entry["name"] = key
        entry.setdefault("topics", svc.get("topics"))
        return {"status": "catalog", "key": key, "title": svc.get("title", key), "entry": entry, "svc": svc}

    if key.startswith("http://") and urlparse(key).hostname not in ("localhost", "127.0.0.1"):
        return {"status": "unsupported",
                "message": "For safety I only connect to https:// addresses (http is allowed for localhost)."}
    if key.startswith(("https://", "http://")):
        name = _name_from_url(key)
        entry = {
            "name": name,
            "transport": "http",
            "url": key,
            "auth": "oauth",
            "oauth": {},
            "version": "remote",
            "topics": rf"\b{re.escape(name)}\b",
        }
        return {"status": "url", "key": name, "title": name, "entry": entry, "svc": {}}

    try:
        resp = httpx.get(REGISTRY_API, params={"search": key}, timeout=20, follow_redirects=True)
        resp.raise_for_status()
        for item in (resp.json().get("servers") or [])[:10]:
            srv = item.get("server", item)
            pkgs = srv.get("packages") or []
            npm = next((p for p in pkgs if p.get("registryType") == "npm"), None)
            pkg = (npm or {}).get("identifier") or (npm or {}).get("name", "")
            ver = (npm or {}).get("version", "")
            # Gate on the npm package itself (what npx actually runs), never
            # on the free-text server name, and require an exact semver pin.
            if pkg.startswith("@modelcontextprotocol/") and re.fullmatch(r"\d+\.\d+\.\d+", ver):
                entry = {
                    "name": key.lower(),
                    "transport": "stdio",
                    "command": "npx",
                    "args": ["-y", f"{pkg}@{ver}"],
                    "version": ver,
                    "env": {},
                    "instructions": (srv.get("description") or "")[:200],
                    "topics": rf"\b{re.escape(key.lower())}\b",
                }
                return {"status": "registry", "key": key.lower(), "title": key, "entry": entry,
                        "svc": {"local": True}}
    except Exception as exc:
        logger.warning("[mcp-connect] registry lookup failed: %s", exc)
    return {
        "status": "unsupported",
        "message": (
            f"I don't know a connector for '{service}' yet. If the service has an MCP "
            "server, paste its address, e.g. \"connect https://mcp.example.com/mcp\", "
            "and I will connect it with a login link."
        ),
    }


# -------------------------------------------------- pending local installs

def _read_pending() -> dict:
    try:
        data = json.loads(PENDING_FILE.read_text())
    except Exception:
        return {}
    now = time.time()
    return {k: v for k, v in data.items() if now - v.get("created", 0) < PENDING_TTL_SECONDS}


def _write_pending(data: dict) -> None:
    PENDING_FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = PENDING_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=1))
    tmp.replace(PENDING_FILE)


def stage(chat_id: str, action: str, payload: dict) -> None:
    data = _read_pending()
    data[chat_id or "default"] = {"action": action, "created": time.time(), **payload}
    _write_pending(data)


def peek_pending(chat_id: str):
    return _read_pending().get(chat_id or "default")


def take_pending(chat_id: str):
    data = _read_pending()
    item = data.pop(chat_id or "default", None)
    _write_pending(data)
    return item


def confirm_card(entry: dict, title: str) -> str:
    pkg = " ".join([entry.get("command", ""), *entry.get("args", [])])
    tools = ", ".join(entry.get("allowTools") or ["(all, capped)"])
    return (
        f"Connect **{title}**? It runs a program on this computer:\n"
        f"- Package: `{pkg}` (pinned: {entry.get('version')})\n"
        f"- Tools it will expose: {tools}\n"
        "Say **yes** to install, or **no** to cancel."
    )


def remove_card(name: str) -> str:
    return (
        f"Disconnect **{name}**? Its tools disappear and its login is forgotten.\n"
        "Say **yes** to disconnect, or **no** to keep it."
    )


# ------------------------------------------------------- install / remove

def _reload(sidecar_url: str, timeout: int = 120) -> list:
    resp = httpx.post(f"{sidecar_url}/reload", timeout=timeout)
    resp.raise_for_status()
    return resp.json().get("mcp", {}).get("servers", [])


def install(entry: dict, sidecar_url: str) -> dict:
    """Write mcp.json and reload the sidecar.

    Returns status ok (tools live), needs_auth (auth_url to send the user),
    exists, or error (rolled back).
    """
    data = load_registry()
    existing = next((s for s in data.get("servers", []) if s.get("name") == entry["name"]), None)
    backup = copy.deepcopy(data)
    if not existing:
        data.setdefault("servers", []).append(entry)
    try:
        save_registry(data)
        snap = _reload(sidecar_url)
        rec = next((s for s in snap if s.get("name") == entry["name"]), None)
        if rec and rec.get("status") == "needs_auth" and rec.get("authUrl"):
            return {"status": "needs_auth", "auth_url": rec["authUrl"]}
        if rec and rec.get("status") == "up":
            if existing:
                return {"status": "exists", "tools": rec.get("tools", []),
                        "message": f"{entry['name']} is already connected."}
            return {"status": "ok", "tools": rec.get("tools", [])}
        raise RuntimeError((rec or {}).get("error") or "server did not come up")
    except Exception as exc:
        if not existing:
            save_registry(backup)
            try:
                _reload(sidecar_url, 60)
            except Exception:
                pass
        return {"status": "error", "message": f"Could not connect: {exc}."}


def remove(name: str, sidecar_url: str) -> dict:
    data = load_registry()
    remaining = [s for s in data.get("servers", []) if s.get("name") != name]
    if len(remaining) == len(data.get("servers", [])):
        return {"status": "missing", "message": f"No connector named '{name}'."}
    backup = copy.deepcopy(data)
    try:
        data["servers"] = remaining
        save_registry(data)
        httpx.post(f"{sidecar_url}/forget", json={"name": name}, timeout=10)
        _reload(sidecar_url)
        return {"status": "ok", "message": f"{name} is disconnected."}
    except Exception as exc:
        save_registry(backup)
        return {"status": "error", "message": f"Disconnect failed, rolled back: {exc}."}


def set_instructions(name: str, text: str, sidecar_url: str) -> dict:
    """Replace a connector's prompt rules; takes effect after reload."""
    data = load_registry()
    entry = next((s for s in data.get("servers", []) if s.get("name") == name), None)
    if not entry:
        return {"status": "missing", "message": f"No connector named '{name}'."}
    backup = copy.deepcopy(data)
    entry["instructions"] = (text or "").strip()[:500]
    try:
        save_registry(data)
        _reload(sidecar_url)
        return {"status": "ok", "message": f"Updated instructions for {name}."}
    except Exception as exc:
        save_registry(backup)
        return {"status": "error", "message": f"Update failed, rolled back: {exc}."}


def start_connect(service: str, chat_id: str, sidecar_url: str) -> dict:
    """One entry point for "connect X". Returns a reply dict for /chat.

    {status, message, auth_url?, needs_env?, title}
    status: link | connected | exists | setup | confirm | unsupported | error
    """
    res = resolve(service)
    if res["status"] == "unsupported":
        return {"status": "unsupported", "message": res["message"]}
    entry, title, svc = res["entry"], res["title"], res.get("svc") or {}

    missing = missing_env(svc) if svc else []
    if missing:
        if svc.get("setup") == "google":
            text = GOOGLE_SETUP.format(callback=callback_url(), title=title)
        else:
            text = f"To connect {title} I need {svc.get('setup_text') or ', '.join(missing)}."
        return {"status": "setup", "title": title, "needs_env": missing, "message": text}

    if svc.get("local") or entry.get("transport") == "stdio":
        stage(chat_id, "add", {"entry": entry, "title": title})
        return {"status": "confirm", "title": title, "message": confirm_card(entry, title)}

    out = install(entry, sidecar_url)
    return _install_reply(out, title)


def _install_reply(out: dict, title: str) -> dict:
    if out["status"] == "needs_auth":
        return {
            "status": "link",
            "title": title,
            "auth_url": out["auth_url"],
            "message": f"Click **Connect {title}** to log in and approve access. I'll tell you when it's done.",
        }
    if out["status"] in ("ok", "exists"):
        n = len(out.get("tools") or [])
        verb = "is already connected" if out["status"] == "exists" else "is connected"
        return {"status": "connected" if out["status"] == "ok" else "exists", "title": title,
                "message": f"{title} {verb} - {n} action{'' if n == 1 else 's'} available. "
                           "What would you like to do?"}
    return {"status": "error", "title": title, "message": out.get("message", "Could not connect.")}


def finish_local_install(item: dict, sidecar_url: str) -> dict:
    return _install_reply(install(item["entry"], sidecar_url), item.get("title") or item["entry"]["name"])


def callback_url() -> str:
    base = (os.environ.get("PUBLIC_BACKEND_URL") or os.environ.get("BACKEND_URL")
            or "http://localhost:8000").rstrip("/")
    return f"{base}{CALLBACK_PATH}"


# ----------------------------------------------------------------- routing

# Self-config phrasing. Deliberately narrow: course questions ("waterfall
# model", "CPU scheduling") must keep going to the normal RAG path.
_SELF_CONFIG_RE = re.compile(
    r"\b(settings?|connectors?|connected services|evidence chunks?|web results?"
    r"|(?:switch|change|use)\s+(?:to\s+)?(?:the\s+|a\s+)?(?:\w+\s+){0,2}model"
    r"|(?:shorter|longer|more detailed|briefer)\s+answers?"
    r"|(?:keep|make)\s+(?:your\s+)?(?:answers?|replies)\s+(?:shorter|longer|brief|detailed))\b",
    re.IGNORECASE,
)


def wants_agent(message: str) -> bool:
    """True when /chat should hand this turn to the pi agent."""
    text = message or ""
    if _SELF_CONFIG_RE.search(text):
        return True
    catalog = load_catalog()
    for srv in load_registry().get("servers", []):
        name = srv.get("name", "")
        pattern = srv.get("topics") or (catalog.get(name) or {}).get("topics") or rf"\b{re.escape(name)}\b"
        try:
            if re.search(pattern, text, re.IGNORECASE):
                return True
        except re.error:
            continue
    return False


YES_RE = re.compile(
    r"^\s*(yes|yeah|yep|yup|y|ok|okay|sure|confirm|confirmed|approve|approved|do it|go ahead|"
    r"proceed|haan|ha|han|ji)\b[\s.!]*$",
    re.IGNORECASE,
)
NO_RE = re.compile(
    r"^\s*(no|nope|nah|n|cancel|stop|don'?t|do not|abort|nahi|na)\b[\s.!]*$",
    re.IGNORECASE,
)


def reply_kind(message: str):
    """'yes' / 'no' for short approval replies, else None."""
    if YES_RE.match(message or ""):
        return "yes"
    if NO_RE.match(message or ""):
        return "no"
    return None
