"""Live web search so answers are not limited to the model's training cutoff.

Primary: Gemini Google Search grounding (uses GEMINI_API_KEY).
Fallback: DuckDuckGo text results (no extra key).
"""

import logging
import os
from datetime import date
from typing import List, Optional
from urllib.parse import urlparse

import httpx

import config
from modules.providers import gemini_registry, ProviderError

logger = logging.getLogger(__name__)


def normalize_search_query(message: str) -> str:
    """Anchor a resolved search query to today's date."""
    query = " ".join((message or "").split())
    return f"{query} current as of {date.today().isoformat()}"


def should_search(message: str) -> bool:
    text = " ".join((message or "").lower().split())
    if not text or text in config.WEB_SEARCH_SKIP:
        return False
    if len(text.split()) <= 2 and text in config.WEB_SEARCH_SKIP:
        return False
    return True


def _domain(url: str) -> str:
    try:
        host = urlparse(url).netloc or url
        return host.replace("www.", "")[:48]
    except Exception:
        return url[:48]


def _gemini_search(query: str, max_results: int) -> Optional[dict]:
    key = os.getenv("GEMINI_API_KEY", "").strip()
    if not key:
        return None
    try:
        model = gemini_registry.pick("search")
    except ProviderError as exc:
        logger.warning("[search] no Gemini search model: %s", exc)
        return None

    prompt = (
        "Search the public web for this question. "
        "Return short factual bullets with the latest information. "
        "No markdown fences.\n\nQuestion: " + query
    )
    body = {
        "contents": [{"parts": [{"text": prompt}]}],
        "tools": [{"googleSearch": {}}],
    }
    try:
        resp = httpx.post(
            f"{gemini_registry.BASE_URL}/models/{model}:generateContent",
            headers={"x-goog-api-key": key, "Content-Type": "application/json"},
            json=body,
            timeout=40,
        )
        if resp.status_code >= 400:
            resp = httpx.post(
                f"{gemini_registry.BASE_URL}/models/{model}:generateContent",
                headers={"x-goog-api-key": key, "Content-Type": "application/json"},
                json={
                    "contents": [{"parts": [{"text": prompt}]}],
                    "tools": [{"google_search": {}}],
                },
                timeout=40,
            )
        resp.raise_for_status()
        data = resp.json()
    except Exception as exc:
        logger.warning("[search] Gemini Google Search failed: %s", exc)
        return None

    candidates = data.get("candidates") or []
    if not candidates:
        return None
    cand = candidates[0]
    parts = ((cand.get("content") or {}).get("parts") or [])
    text = " ".join(p.get("text", "") for p in parts if p.get("text")).strip()
    meta = cand.get("groundingMetadata") or cand.get("grounding_metadata") or {}
    chunks = meta.get("groundingChunks") or meta.get("grounding_chunks") or []
    sources = []
    for chunk in chunks[:max_results]:
        web = chunk.get("web") or {}
        title = web.get("title") or _domain(web.get("uri") or "")
        uri = web.get("uri") or ""
        if title or uri:
            sources.append({"title": title, "url": uri})
    if not text and not sources:
        return None
    logger.info("[search] Gemini grounded %d sources via %s", len(sources), model)
    return {"text": text, "sources": sources, "provider": "google"}


def _duckduckgo_search(query: str, max_results: int) -> Optional[dict]:
    try:
        from ddgs import DDGS
    except ImportError:
        logger.warning("[search] ddgs is not installed")
        return None
    try:
        rows = list(DDGS().text(query, max_results=max_results))
    except Exception as exc:
        logger.warning("[search] DuckDuckGo failed: %s", exc)
        return None
    if not rows:
        return None
    bullets = []
    sources = []
    for row in rows:
        title = row.get("title") or ""
        body = row.get("body") or ""
        href = row.get("href") or ""
        if body:
            bullets.append(f"- {title}: {body}" if title else f"- {body}")
        if title or href:
            sources.append({"title": title or _domain(href), "url": href})
    logger.info("[search] DuckDuckGo returned %d results", len(rows))
    return {
        "text": "\n".join(bullets),
        "sources": sources,
        "provider": "duckduckgo",
    }


def web_search(query: str, max_results: int = None) -> dict:
    """Return {text, sources, provider} or an empty payload."""
    empty = {"text": "", "sources": [], "provider": None}
    q = normalize_search_query(query)
    if not q:
        return empty
    limit = max_results or config.WEB_SEARCH_RESULTS
    result = _gemini_search(q, limit) or _duckduckgo_search(q, limit)
    return result or empty


def format_web_context(result: dict) -> str:
    if not result or not result.get("text"):
        return ""
    lines = [result["text"]]
    sources: List[dict] = result.get("sources") or []
    if sources:
        lines.append("Sources:")
        for item in sources:
            title = item.get("title") or "source"
            url = item.get("url") or ""
            lines.append(f"- {title} {url}".strip())
    return "\n".join(lines)


def web_source_labels(result: dict) -> List[str]:
    labels = []
    for item in result.get("sources") or []:
        title = item.get("title") or _domain(item.get("url") or "")
        if title:
            labels.append(f"web: {title}")
    return labels
