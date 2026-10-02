"""Agent + connector HTTP layer.

- agent_turn(): called first by /chat. Handles yes/no approvals, "connect X",
  "disconnect X", download links, and hands connected-service requests to the
  pi sidecar. Returns None when the turn should go through normal RAG chat.
- router: endpoints the sidecar's tools call back into (/agent/answer, ...)
  plus the connect-link callback and the connectors/secrets API for the UI.
"""

import html
import logging
import re
from typing import Optional

import httpx
from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.responses import HTMLResponse

import config
from modules import mcp_connect
from modules.chats import get_chat_store

logger = logging.getLogger(__name__)

router = APIRouter()

_LOCAL_HOSTS = {"127.0.0.1", "::1", "localhost", "testclient"}


def _require_local(request: Request) -> None:
    """Keys, connector changes and tool callbacks are for this machine only."""
    host = request.client.host if request.client else ""
    if host not in _LOCAL_HOSTS:
        raise HTTPException(status_code=403, detail="Only allowed from this computer")


def _sidecar() -> str:
    return config.PI_SIDECAR_URL


async def _sidecar_get(path: str, timeout: float = 5) -> dict:
    async with httpx.AsyncClient(timeout=timeout) as client:
        resp = await client.get(f"{_sidecar()}{path}")
        resp.raise_for_status()
        return resp.json()


async def _sidecar_post(path: str, body: dict, timeout: Optional[float] = None) -> dict:
    async with httpx.AsyncClient(timeout=timeout or config.PI_SIDECAR_TIMEOUT) as client:
        resp = await client.post(f"{_sidecar()}{path}", json=body)
        data = resp.json() if resp.content else {}
        if resp.status_code >= 400:
            raise RuntimeError(data.get("error") or f"sidecar HTTP {resp.status_code}")
        return data


def _payload(text: str, **extra) -> dict:
    payload = {"format": "text", "text": text, "table": None, "chart": None}
    payload.update({k: v for k, v in extra.items() if v is not None})
    return payload


def _finish(chat_id: str, message: str, payload: dict, sources=None, tools=None) -> dict:
    if tools:
        payload["tools"] = tools
    store = get_chat_store()
    chat = store.append_turn(chat_id, message, payload.get("text", ""), display=payload,
                             sources=sources or [])
    out = {
        "response": payload.get("text", ""),
        "sources": sources or [],
        "display": payload,
        "chat_id": chat["id"],
        "title": chat.get("title"),
        "agent": True,
    }
    if tools:
        out["tools_used"] = tools
    return out


def _connect_payload(reply: dict) -> dict:
    extra = {}
    if reply.get("auth_url"):
        extra["connect"] = {"title": reply.get("title"), "url": reply["auth_url"]}
    if reply.get("needs_env"):
        extra["secrets"] = {"title": reply.get("title"), "names": reply["needs_env"]}
    if reply.get("status") == "confirm":
        extra["confirm"] = {"summary": reply.get("message", "")}
    return _payload(reply["message"], **extra)


def _is_connect_command(message: str, service: str) -> bool:
    """Only intercept clear connect requests, not "how do I connect to wifi"."""
    if service.startswith(("https://", "http://")) or service in mcp_connect.load_catalog():
        return True
    words = message.split()
    return len(words) <= 6 and re.match(r"^\s*(please\s+)?(connect|hook up|integrate)\b", message, re.I)


async def agent_turn(message: str, chat: dict) -> Optional[dict]:
    """Handle agent/connector turns. None -> caller continues with RAG chat."""
    chat_id = chat["id"]
    text = (message or "").strip()
    kind = mcp_connect.reply_kind(text)

    # 1) yes/no to a parked tool action (e.g. "create event ...").
    if kind:
        try:
            pending = (await _sidecar_get(f"/pending?chat_id={chat_id}")).get("pending")
        except Exception:
            pending = None
        if pending:
            out = await _sidecar_post("/confirm", {"chat_id": chat_id, "approve": kind == "yes"})
            tools = [out["tool"]] if out.get("tool") else None
            return _finish(chat_id, message, _payload(out.get("text", "")), tools=tools)

        # 2) yes/no to a staged local install or a disconnect.
        item = mcp_connect.peek_pending(chat_id)
        if item:
            mcp_connect.take_pending(chat_id)
            if kind == "no":
                return _finish(chat_id, message, _payload("Okay, cancelled. Nothing was changed."))
            if item["action"] == "add":
                reply = mcp_connect.finish_local_install(item, _sidecar())
                return _finish(chat_id, message, _connect_payload(reply))
            if item["action"] == "remove":
                out = mcp_connect.remove(item["name"], _sidecar())
                return _finish(chat_id, message, _payload(out["message"]))

    # 3) "disconnect google calendar"
    name = mcp_connect.detect_disconnect(text)
    if name:
        mcp_connect.stage(chat_id, "remove", {"name": name})
        card = mcp_connect.remove_card(name)
        return _finish(chat_id, message, _payload(card, confirm={"summary": card}))

    # 4) "connect google calendar" / "connect https://mcp.example.com/mcp"
    service = mcp_connect.detect_service(text)
    if service and _is_connect_command(text, service):
        try:
            reply = mcp_connect.start_connect(service, chat_id, _sidecar())
        except Exception as exc:
            reply = {"status": "error", "message": f"Could not start the connection: {exc}"}
        if reply["status"] == "error" and re.search(
            r"connection attempts failed|connection refused|connecterror", reply["message"], re.I
        ):
            reply["message"] = (
                "The agent runtime is not running, so I can't connect services yet. "
                "Start the app with ./start.sh (it launches the runtime too)."
            )
        return _finish(chat_id, message, _connect_payload(reply))

    # 5) "download the notes from <link>"
    try:
        from modules.fetch_agent import wants_download, download_pdf
        url = wants_download(text)
    except Exception:
        url = None
    if url:
        import asyncio
        out = await asyncio.to_thread(download_pdf, url, chat_id)
        return _finish(chat_id, message, _payload(out.get("message", "")))

    # 6) requests for a connected service or self-config -> pi agent.
    if not mcp_connect.wants_agent(text):
        return None
    try:
        out = await _sidecar_post("/run", {"chat_id": chat_id, "message": text})
    except Exception as exc:
        logger.warning("[agent] sidecar unavailable, falling back to RAG: %s", exc)
        return None
    tools = out.get("tools_used") or []
    confirmation = out.get("confirmation")
    if confirmation:
        question = (
            f"I'm ready to do this:\n{confirmation['summary']}\n\n"
            "Shall I go ahead? Say **yes** or **no**."
        )
        return _finish(chat_id, message, _payload(question, confirm=confirmation), tools=tools)
    answer = out.get("text") or "I couldn't complete that. Please try rephrasing."
    return _finish(chat_id, message, _payload(answer), tools=tools)


# ------------------------------------------------------------------ routes

@router.post("/agent/run")
async def agent_run(request: Request, message: str = Form(...), chat_id: Optional[str] = Form(None)):
    """Send one turn straight to the pi agent (no RAG routing)."""
    store = get_chat_store()
    chat = store.get_or_create(chat_id)
    try:
        out = await _sidecar_post("/run", {"chat_id": chat["id"], "message": message})
    except Exception as exc:
        raise HTTPException(status_code=503, detail=f"Agent runtime unavailable: {exc}")
    return {**out, "chat_id": chat["id"]}


@router.post("/agent/answer")
async def agent_answer(
    request: Request,
    message: str = Form(...),
    use_rag: bool = Form(True),
    use_web: bool = Form(False),
    chat_id: Optional[str] = Form(None),
):
    """Retrieval only (no LLM): the sidecar's rag_search / web_search tools."""
    _require_local(request)
    import asyncio
    from modules.agent import answer
    from modules.rag import get_rag_engine

    store = get_chat_store()
    history = store.llm_history(chat_id) if chat_id else []
    # Files fetched from other chats stay private to those chats.
    by_chat = store.documents_by_chat()
    own = set(by_chat.get(chat_id or "", []))
    blocked = sorted({f for cid, files in by_chat.items() if cid != chat_id for f in files} - own)
    return await asyncio.to_thread(
        answer,
        message,
        get_rag_engine() if use_rag else None,
        history,
        use_rag,
        use_web,
        None,
        blocked or None,
    )


@router.post("/agent/connector")
async def agent_connector(
    request: Request,
    action: str = Form(...),
    name: Optional[str] = Form(None),
    instructions: Optional[str] = Form(None),
    chat_id: Optional[str] = Form(None),
):
    """The sidecar's manage_connector tool."""
    _require_local(request)
    if action == "list":
        names = sorted(mcp_connect.installed_names())
        return {"message": "Connected: " + (", ".join(names) if names else "nothing yet")}
    if not name:
        return {"message": "Which service?"}
    if action == "add":
        reply = mcp_connect.start_connect(name, chat_id or "default", _sidecar())
        if reply.get("auth_url"):
            reply["message"] += f"\nLogin link: {reply['auth_url']}"
        return {"message": reply["message"]}
    if action == "remove":
        mcp_connect.stage(chat_id or "default", "remove", {"name": name})
        return {"card": mcp_connect.remove_card(name)}
    if action == "instructions":
        return mcp_connect.set_instructions(name, instructions or "", _sidecar())
    return {"message": f"Unknown action '{action}'"}


@router.get("/agent/config")
async def agent_config_get(request: Request):
    from modules.agent_config import get_config
    cfg = get_config()
    try:
        cfg["sidecar"] = await _sidecar_get("/health", timeout=2)
    except Exception:
        cfg["sidecar"] = {"status": "down"}
    return cfg


@router.post("/agent/config")
async def agent_config_post(request: Request):
    _require_local(request)
    from modules.agent_config import update_config
    try:
        patch = await request.json()
        return {"config": update_config(patch)}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.post("/fetch-url")
async def fetch_url(request: Request, url: str = Form(...), chat_id: Optional[str] = Form(None)):
    """The sidecar's fetch_notes tool: download a PDF link (public addresses only)."""
    _require_local(request)
    import asyncio
    from modules.fetch_agent import download_pdf, fetch_from_page

    if url.lower().split("?")[0].endswith(".pdf"):
        return await asyncio.to_thread(download_pdf, url, chat_id)
    found = await asyncio.to_thread(fetch_from_page, url)
    if found.get("status") == "found":
        return await asyncio.to_thread(download_pdf, found["links"][0], chat_id)
    return found


@router.get("/connectors")
async def list_connectors():
    """Connected services (live status) plus the catalog for the UI."""
    try:
        live = (await _sidecar_get("/config", timeout=3)).get("mcp", {}).get("servers", [])
        sidecar = "up"
    except Exception:
        live, sidecar = [], "down"
    by_name = {s["name"]: s for s in live}
    catalog = mcp_connect.load_catalog()
    connected = []
    for srv in mcp_connect.load_registry().get("servers", []):
        name = srv.get("name")
        rec = by_name.get(name, {})
        connected.append({
            "name": name,
            "title": (catalog.get(name) or {}).get("title", name),
            "status": rec.get("status", "unknown" if sidecar == "down" else "down"),
            "tools": rec.get("tools", []),
            "confirm_tools": rec.get("confirmTools", []),
            "error": rec.get("error"),
        })
    available = [
        {"key": k, "title": v.get("title", k)} for k, v in catalog.items()
    ]
    return {"sidecar": sidecar, "connected": connected, "available": available}


@router.delete("/connectors/{name}")
async def delete_connector(request: Request, name: str):
    _require_local(request)
    out = mcp_connect.remove(name, _sidecar())
    if out["status"] == "missing":
        raise HTTPException(status_code=404, detail=out["message"])
    return out


@router.post("/secrets")
async def save_secret(request: Request, name: str = Form(...), value: str = Form(...)):
    """Save a connector key to .env. The value is never echoed or logged."""
    _require_local(request)
    try:
        mcp_connect.set_secret(name, value)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return {"status": "ok", "name": name}


_CALLBACK_PAGE = """<!doctype html><html><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{title}</title>
<style>body{{font-family:system-ui,sans-serif;display:grid;place-items:center;min-height:100vh;margin:0;
background:#0f1115;color:#e8e8e8}}main{{max-width:420px;padding:24px;text-align:center}}
h1{{font-size:1.3rem}}p{{color:#aaa}}</style></head>
<body><main><h1>{title}</h1><p>{detail}</p><p>You can close this tab.</p></main>
<script>
try {{ window.opener && window.opener.postMessage({message}, window.location.origin); }} catch (e) {{}}
setTimeout(function () {{ if (window.opener) window.close(); }}, 1500);
</script></body></html>"""


@router.get(mcp_connect.CALLBACK_PATH, response_class=HTMLResponse)
async def connect_callback(request: Request, code: str = "", state: str = "", error: str = ""):
    """OAuth redirect target for every remote connector."""
    import json

    name = state.split(".", 1)[0] if state else ""
    catalog = mcp_connect.load_catalog()
    title = (catalog.get(name) or {}).get("title", name or "Service")

    def page(ok: bool, detail: str):
        msg = {"type": "connector", "ok": ok, "name": name, "title": title, "detail": detail}
        return HTMLResponse(_CALLBACK_PAGE.format(
            title=html.escape(f"{title} connected" if ok else f"{title} not connected"),
            detail=html.escape(detail),
            message=json.dumps(msg).replace("</", "<\\/"),
        ), status_code=200 if ok else 400)

    if error or not code or not name:
        return page(False, f"Login was not completed ({error or 'missing code'}).")
    try:
        out = await _sidecar_post("/auth/finish", {"name": name, "code": code, "state": state}, timeout=60)
    except Exception as exc:
        return page(False, f"Could not finish the login: {exc}")
    rec = next((s for s in out.get("mcp", {}).get("servers", []) if s.get("name") == name), {})
    if rec.get("status") != "up":
        return page(False, rec.get("error") or "The service did not come online after login.")
    n = len(rec.get("tools") or [])
    noun = "action is" if n == 1 else "actions are"
    return page(True, f"{n} {noun} now available. Go back to the assistant and ask away.")
