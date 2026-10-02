"""In-chat download agent (OpenClaw-style, human-in-the-loop).

The user says "download BAI701 notes <link>" and the agent fetches the file
into this server and indexes it like an upload - no manual download/upload.

Two paths:
  1. Direct PDF link -> download, validate, index, attach to chat.
  2. Web page link -> scan for PDF links (same-origin first). If the page is
     a login wall or has no downloadable files, STOP and ask the user
     (paste a direct link, or log in and share the file). Never ask for or
     store passwords.
"""

import ipaddress
import logging
import re
import socket
from pathlib import Path
from typing import Dict, List, Optional
from urllib.parse import urljoin, urlparse

import httpx

import config

logger = logging.getLogger(__name__)

FETCH_TIMEOUT = 30
FETCH_HEADERS = {
    "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) voice-assistant-fetch/1.0"
}
LOGIN_HINTS = (
    "log in",
    "login",
    "sign in",
    "signin",
    "create account",
    "register to download",
    "password",
)
PDF_CONTENT_TYPES = ("application/pdf", "application/octet-stream")

URL_RE = re.compile(r"https?://[^\s<>\"]+")
FETCH_INTENT_RE = re.compile(
    r"\b(download|fetch|get me|grab|pull|save)\b.*\b(notes?|pdf|paper|papers|"
    r"material|slides?|ppt|question bank|model paper|pyq)\b"
    r"|\b(notes?|pdf|paper)\b.*\b(download|fetch|link)\b",
    re.IGNORECASE,
)


def _check_public(request: httpx.Request) -> None:
    """Refuse non-http(s) and private/loopback targets (also on redirects).

    The agent fetches links on the user's behalf from this server, so a link
    must never reach the local machine or the LAN (router admin, metadata
    services, the sidecar itself).
    """
    url = request.url
    if url.scheme not in ("http", "https") or not url.host:
        raise httpx.RequestError(f"blocked URL scheme: {url.scheme}", request=request)
    try:
        infos = socket.getaddrinfo(url.host, url.port or (443 if url.scheme == "https" else 80))
    except socket.gaierror as exc:
        raise httpx.RequestError(f"cannot resolve {url.host}", request=request) from exc
    for info in infos:
        ip = ipaddress.ip_address(info[4][0])
        if not ip.is_global:
            raise httpx.RequestError(f"blocked private address for {url.host}", request=request)


def _client() -> httpx.Client:
    return httpx.Client(
        headers=FETCH_HEADERS,
        timeout=FETCH_TIMEOUT,
        follow_redirects=True,
        max_redirects=5,
        event_hooks={"request": [_check_public]},
    )


def wants_download(message: str) -> Optional[str]:
    """Return the first URL in a download-intent message, else None."""
    if not message or not FETCH_INTENT_RE.search(message):
        return None
    match = URL_RE.search(message)
    return match.group(0).rstrip(").,") if match else None


def _safe_filename(url: str, content_disposition: str = "") -> str:
    name = ""
    if content_disposition:
        match = re.search(
            r"filename\*?=(?:UTF-8''|\")?([^\";\r\n]+)", content_disposition
        )
        if match:
            name = match.group(1).strip().strip('"')
    if not name:
        name = Path(urlparse(url).path).name or "downloaded.pdf"
    name = Path(name).name
    name = re.sub(r"[^\w\s.-]", "_", name)
    if not name.lower().endswith(".pdf"):
        name += ".pdf"
    return name or "downloaded.pdf"


def _pdf_links(page_url: str, html: str) -> List[str]:
    links = []
    for match in re.finditer(
        r'href=["\']([^"\']+\.pdf(?:\?[^"\']*)?)["\']', html, re.IGNORECASE
    ):
        full = urljoin(page_url, match.group(1))
        if full not in links:
            links.append(full)
    origin = urlparse(page_url).netloc
    links.sort(key=lambda u: urlparse(u).netloc != origin)
    return links[:10]


def _looks_like_login(status: int, html: str, pdf_links: List[str]) -> bool:
    if status in (401, 403):
        return True
    if pdf_links:
        return False
    lowered = html.lower()
    return 'type="password"' in lowered or (sum(h in lowered for h in LOGIN_HINTS) >= 2)


def download_pdf(url: str, chat_id: Optional[str] = None) -> Dict:
    """Download a direct PDF link, index it, attach to chat. Returns a dict."""
    from modules.rag import get_rag_engine
    from modules.chats import get_chat_store

    try:
        with _client() as client:
            with client.stream("GET", url) as resp:
                resp.raise_for_status()
                ctype = resp.headers.get("content-type", "").lower()
                if (
                    not ctype.startswith(PDF_CONTENT_TYPES)
                    and ".pdf" not in url.lower()
                ):
                    return {
                        "status": "not_a_pdf",
                        "message": (
                            "That link did not serve a PDF "
                            f"(content-type: {ctype or 'unknown'}). Paste a "
                            "direct .pdf link and I will fetch it."
                        ),
                    }
                filename = _safe_filename(
                    str(resp.url), resp.headers.get("content-disposition", "")
                )
                path = config.UPLOADS_DIR / filename
                size = 0
                with open(path, "wb") as f:
                    for chunk in resp.iter_bytes(65536):
                        size += len(chunk)
                        if size > config.MAX_UPLOAD_SIZE:
                            path.unlink(missing_ok=True)
                            return {
                                "status": "too_large",
                                "message": (
                                    f"File exceeds the "
                                    f"{config.MAX_UPLOAD_SIZE // (1024 * 1024)}MB limit."
                                ),
                            }
                        f.write(chunk)
    except httpx.HTTPStatusError as exc:
        if exc.response.status_code in (401, 403):
            return {
                "status": "needs_login",
                "message": (
                    "That file sits behind a login wall, so I cannot fetch it "
                    "myself. Log in on the site and paste a direct PDF link "
                    "here (or upload the file) and I will index it."
                ),
            }
        return {
            "status": "error",
            "message": f"Download failed: HTTP {exc.response.status_code}.",
        }
    except Exception as exc:
        logger.warning("[fetch] download failed: %s", exc)
        return {"status": "error", "message": f"Download failed: {exc}."}

    result = get_rag_engine().add_file(str(path))
    status = result.get("status")
    if status == "skipped" and chat_id:
        get_chat_store().attach_document(chat_id, filename)
        return {
            "status": "success",
            "file": filename,
            "message": (
                f"{filename} is already indexed and attached to this chat. "
                "Ask me anything about it."
            ),
        }
    if status == "success" and chat_id:
        get_chat_store().attach_document(chat_id, filename)
    chunks = result.get("chunks", result.get("total_chunks", "?"))
    return {
        "status": "success" if status == "success" else "error",
        "file": filename,
        "chunks": chunks,
        "message": (
            f"Downloaded and indexed {filename} ({chunks} chunks) into this "
            "chat. Ask me anything about it."
            if status == "success"
            else f"Downloaded {filename} but indexing failed: {result.get('error', 'unknown error')}."
        ),
    }


def fetch_from_page(url: str) -> Dict:
    """Scan a web page for downloadable PDFs. Never logs in anywhere."""
    try:
        with _client() as client:
            resp = client.get(url)
    except Exception as exc:
        return {"status": "error", "message": f"Could not open that page: {exc}."}
    html = resp.text if "text/html" in resp.headers.get("content-type", "") else ""
    links = _pdf_links(str(resp.url), html) if html else []
    if _looks_like_login(resp.status_code, html, links):
        return {
            "status": "needs_login",
            "message": (
                "That page needs a login before files are visible, so I stopped "
                "there. Log in on the site, then paste a direct PDF link here "
                "(or upload the file) and I will index it into this chat."
            ),
        }
    if not links:
        return {
            "status": "no_files",
            "message": (
                "I opened that page but found no downloadable PDF links on it. "
                "Paste a direct .pdf link and I will fetch it."
            ),
        }
    return {"status": "found", "links": links}
