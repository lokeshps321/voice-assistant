"""Self-connect layer (Phase 4): detect -> resolve -> confirm -> install -> auth -> verify.

Resolver order: curated map -> official MCP Registry REST (verified/official
namespaces only) -> unsupported (docker-only reported, not installed).
Nothing installs without the user's yes. Secrets go through POST /secrets
into .env, never through chat history.
"""

import copy
import json
import logging
import re
from pathlib import Path

import httpx

import config

logger = logging.getLogger(__name__)

REGISTRY_FILE = config.BASE_DIR / "agent-runtime" / "mcp.json"
REGISTRY_API = "https://registry.modelcontextprotocol.io/v0/servers"

# chat_id -> {"action": "add"|"remove", "entry"|"name": ...}. Filled by the
# regex path in /chat and by the pi agent's manage_connector tool; consumed
# only when the user replies "yes".
PENDING = {}

CONNECT_RE = re.compile(
    r"\b(connect|link|hook up|integrate|add)\b"
    r"(?:\s+(?:to|my|the|a|an|me|please|account|with|your))*"
    r"\s+([a-z][a-z0-9_-]{1,40})",
    re.IGNORECASE,
)

# Multi-word service names collapsed to registry keys.
ALIASES = {
    "google": "google-calendar",
    "calendar": "google-calendar",
    "notion": "notion",
    "gh": "github",
}

CURATED = {
    "github": {
        "name": "github",
        "transport": "http",
        "url": "https://api.githubcopilot.com/mcp/",
        "headers": {
            "Authorization": "$GITHUB_PAT",
            "X-MCP-Toolsets": "repos,issues,pull_requests",
        },
        "version": "remote",
        "env": {},
        "needs_env": ["GITHUB_PAT"],
        "allowTools": ["list_repos", "list_issues", "create_issue"],
        "destructiveTools": [],
        "instructions": "GitHub repos, issues and pull requests.",
    },
    "google-calendar": {
        "name": "google-calendar",
        "transport": "stdio",
        "command": "npx",
        "args": ["-y", "@cocal/google-calendar-mcp@2.6.3"],
        "version": "2.6.3",
        # Required under npx (package README): path to YOUR Desktop-app
        # OAuth client JSON. Missing -> server stays down -> install rolls back.
        "env": {"GOOGLE_OAUTH_CREDENTIALS": "$GOOGLE_OAUTH_CREDENTIALS"},
        "needs_env": ["GOOGLE_OAUTH_CREDENTIALS"],
        "needs_setup": (
            "a Google Cloud OAuth client (Desktop app) JSON file with the Calendar API "
            "enabled; set GOOGLE_OAUTH_CREDENTIALS in .env to its path, then one "
            "browser login. Test-mode tokens expire every 7 days."
        ),
        "allowTools": ["list-events", "create-event"],
        "destructiveTools": ["delete-event"],
        "instructions": "One-calendar actions only; destructive deletes need per-call confirm.",
    },
    "playwright": {
        "name": "playwright",
        "transport": "stdio",
        "command": "npx",
        "args": ["-y", "@playwright/mcp@0.0.80", "--headless"],
        "version": "0.0.80",
        "env": {},
        "needs_env": [],
        "allowTools": ["browser_navigate", "browser_snapshot", "browser_click"],
        "destructiveTools": [],
        "instructions": "User-driven downloads only.",
    },
}


# Known services found anywhere in a connect request, typos included, so
# "connect to mu google calender" does not resolve the typo "mu".
_KNOWN_SERVICE_RE = [
    ("google-calendar", re.compile(r"\b(google[\s-]*)?(calend[ae]r|gcal)\b", re.I)),
    ("github", re.compile(r"\b(git\s*hub|gh)\b", re.I)),
    ("playwright", re.compile(r"\b(playwright|browser)\b", re.I)),
    ("notion", re.compile(r"\bnotion\b", re.I)),
]


def detect_service(message: str):
    match = CONNECT_RE.search(message or "")
    if not match:
        return None
    for key, pattern in _KNOWN_SERVICE_RE:
        if pattern.search(message):
            return key
    name = match.group(2).lower()
    if name == "google" and re.search(r"google\s+calendar", message or "", re.I):
        return "google-calendar"
    return ALIASES.get(name, name)


def load_registry() -> dict:
    try:
        return json.loads(REGISTRY_FILE.read_text())
    except Exception:
        return {"servers": []}


def save_registry(data: dict) -> None:
    tmp = REGISTRY_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=1) + "\n")
    tmp.replace(REGISTRY_FILE)


def resolve(service: str) -> dict:
    """Resolve a service name to a registry entry or an unsupported report."""
    key = (service or "").lower().strip()
    if key in CURATED:
        return {"status": "curated", "entry": copy.deepcopy(CURATED[key])}
    try:
        resp = httpx.get(
            REGISTRY_API, params={"search": key}, timeout=20, follow_redirects=True
        )
        resp.raise_for_status()
        for item in (resp.json().get("servers") or [])[:10]:
            srv = item.get("server", item)
            name = str(srv.get("name", ""))
            if "docker" in name.lower() and not srv.get("packages"):
                continue
            pkgs = srv.get("packages") or []
            npm = next((p for p in pkgs if p.get("registryType") == "npm"), None)
            pkg = (npm or {}).get("name", "")
            ver = (npm or {}).get("version", "")
            # Gate on the npm package itself (what npx actually runs), never
            # on the free-text server name, and require an exact semver pin.
            if pkg.startswith("@modelcontextprotocol/") and re.fullmatch(
                r"\d+\.\d+\.\d+", ver
            ):
                return {
                    "status": "registry",
                    "entry": {
                        "name": key,
                        "transport": "stdio",
                        "command": "npx",
                        "args": ["-y", f"{pkg}@{ver}"],
                        "version": ver,
                        "env": {},
                        "needs_env": [],
                        "allowTools": [],
                        "destructiveTools": [],
                        "instructions": srv.get("description", "")[:200],
                    },
                }
    except Exception as exc:
        logger.warning("[mcp-connect] registry lookup failed: %s", exc)
    return {
        "status": "unsupported",
        "message": (
            f"I could not find an official, installable MCP server for "
            f"'{service}'. Tell me the package name and I will wire it."
        ),
    }


def confirm_card(entry: dict) -> str:
    pkg = (
        entry.get("url")
        if entry.get("transport") == "http"
        else " ".join([entry.get("command", ""), *entry.get("args", [])])
    )
    needs = entry.get("needs_env") or []
    if entry.get("needs_setup"):
        needs_text = entry["needs_setup"]
    elif needs:
        needs_text = ", ".join(needs)
    else:
        needs_text = "nothing (one-time browser login at most)"
    return (
        f"Connect **{entry['name']}**?\n"
        f"- Package: `{pkg}` (pinned: {entry.get('version')})\n"
        f"- Transport: {entry.get('transport')}\n"
        f"- Needs from you: {needs_text}\n"
        f"- Tools it will expose: {', '.join(entry.get('allowTools') or ['(all, capped)'])}\n"
        "Reply **yes** to install, anything else to cancel."
    )


def install(entry: dict, sidecar_url: str) -> dict:
    """Write mcp.json, reload sidecar, roll back on failure."""
    data = load_registry()
    if any(s.get("name") == entry["name"] for s in data.get("servers", [])):
        return {"status": "exists", "message": f"{entry['name']} is already connected."}
    backup = copy.deepcopy(data)
    data.setdefault("servers", []).append(
        {k: v for k, v in entry.items() if k not in ("needs_env", "needs_setup")}
    )
    try:
        save_registry(data)
        resp = httpx.post(f"{sidecar_url}/reload", timeout=90)
        resp.raise_for_status()
        snap = resp.json().get("mcp", {}).get("servers", [])
        rec = next((s for s in snap if s.get("name") == entry["name"]), None)
        if not rec or rec.get("status") != "up":
            raise RuntimeError((rec or {}).get("error") or "server did not come up")
        return {"status": "ok", "message": f"{entry['name']} is live."}
    except Exception as exc:
        save_registry(backup)
        try:
            httpx.post(f"{sidecar_url}/reload", timeout=60)
        except Exception:
            pass
        return {"status": "error", "message": f"Install failed, rolled back: {exc}."}


# Self-config phrasing. Deliberately narrow: course questions ("waterfall
# model", "CPU scheduling") must keep going to the normal RAG path.
_SELF_CONFIG_RE = re.compile(
    r"\b(settings?|connectors?|disconnect|evidence chunks?|web results?"
    r"|(?:switch|change|use)\s+(?:to\s+)?(?:the\s+|a\s+)?(?:\w+\s+){0,2}model"
    r"|(?:shorter|longer|more detailed|briefer)\s+answers?"
    r"|(?:keep|make)\s+(?:your\s+)?(?:answers?|replies)\s+(?:shorter|longer|brief|detailed))\b",
    re.IGNORECASE,
)

# Phrases that only make sense if that connector is installed.
_CONNECTOR_TOPICS = {
    "google-calendar": r"\b(my calendar|calendar|meeting|appointment|remind me|am i free)\b",
    "github": r"\b(github|my repos?|pull requests?|open issues?|create an? issue)\b",
}


def wants_agent(message: str) -> bool:
    """True when /chat should hand this turn to the pi agent."""
    text = message or ""
    if _SELF_CONFIG_RE.search(text):
        return True
    installed = {s.get("name") for s in load_registry().get("servers", [])}
    return any(
        name in installed and re.search(pattern, text, re.IGNORECASE)
        for name, pattern in _CONNECTOR_TOPICS.items()
    )


def stage(keys, action: str, payload: dict) -> None:
    for k in keys:
        if k:
            PENDING[k] = {"action": action, **payload}


def take_pending(keys):
    for k in keys:
        item = PENDING.pop(k, None) if k else None
        if item:
            for other in keys:
                PENDING.pop(other, None)
            return item
    return None


def remove_card(name: str) -> str:
    return (
        f"Remove connector **{name}**? Its tools will disappear on the next turn.\n"
        "Reply **yes** to remove, anything else to cancel."
    )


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
        httpx.post(f"{sidecar_url}/reload", timeout=90).raise_for_status()
        return {"status": "ok", "message": f"Updated instructions for {name}."}
    except Exception as exc:
        save_registry(backup)
        return {"status": "error", "message": f"Update failed, rolled back: {exc}."}


def remove(name: str, sidecar_url: str) -> dict:
    data = load_registry()
    remaining = [s for s in data.get("servers", []) if s.get("name") != name]
    if len(remaining) == len(data.get("servers", [])):
        return {"status": "missing", "message": f"No connector named '{name}'."}
    backup = copy.deepcopy(data)
    try:
        data["servers"] = remaining
        save_registry(data)
        httpx.post(f"{sidecar_url}/reload", timeout=90).raise_for_status()
        return {"status": "ok", "message": f"{name} removed."}
    except Exception as exc:
        save_registry(backup)
        return {"status": "error", "message": f"Remove failed, rolled back: {exc}."}
