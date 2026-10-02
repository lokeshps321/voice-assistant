"""Agentic RAG router: decides docs -> web -> general with corrective retry.

Centralizes the follow-up/topic logic currently duplicated in app.py
so the Pi Agent SDK can call one entry point: answer().
"""

import logging
import re
from typing import Dict, List, Optional

import config

logger = logging.getLogger(__name__)

# Format requests ("with a diagram", "as a table") decide the ANSWER SHAPE
# but pollute the SEARCH embedding, so they are stripped before retrieval.
_FORMAT_STRIP_PATTERNS = [
    r"\b(and\s+)?(provide|show|give|draw|generate|create)\s+(me\s+)?an?\s+"
    r"(diagram|flowchart|flow\s*chart|concept\s*map|table|chart|graph|plot)"
    r"(\s+of\b|\s+illustrating\b.*|\s+showing\b.*)?",
    r"^\s*(draw|sketch)\s+(me\s+)?(the\s+)?",
    r"\bwith\s+(an?\s+)?(diagram|flowchart|flow\s*chart|concept\s*map|table|chart|graph|plot)\b",
    r"\bas\s+an?\s+(table|diagram|chart|graph|flowchart)\b",
    r"\bin\s+(table|tabular|diagram|chart)\s+format\b",
]


def strip_format_request(message: str) -> str:
    """Remove visual-request clauses so search sees the topic, not the shape."""
    text = message or ""
    for pattern in _FORMAT_STRIP_PATTERNS:
        text = re.sub(pattern, " ", text, flags=re.IGNORECASE)
    text = re.sub(r"\s{2,}", " ", text).strip(" .")
    return text or message


def build_search_query(
    message: str,
    history=None,
    rag=None,
    allowed_files: list = None,
    blocked_files: list = None,
) -> tuple:
    """Return (search_query, top_k, is_followup). Pure logic, easy to test."""
    msg_lower = (message or "").lower()
    is_followup = any(kw in msg_lower for kw in config.FOLLOWUP_KEYWORDS)
    is_vague = len(message.split()) < 6 and not any(
        k in msg_lower for k in ["what is", "define", "how does", "who is", "where is"]
    )
    has_topic = len(message.split()) >= 5
    top_k = config.TOP_K_RESULTS

    if is_vague and not is_followup and rag is not None:
        try:
            test = rag.search(
                message,
                top_k=1,
                allowed_files=allowed_files,
                blocked_files=blocked_files,
            )
            if test and test[0][1] < 0.75:
                return message, top_k, False
        except Exception:
            pass

    if (is_followup or is_vague) and history and not has_topic:
        topic = None
        for m in reversed(history[-6:]):
            if m.get("role") == "user" and not any(
                kw in m.get("content", "").lower() for kw in config.FOLLOWUP_KEYWORDS
            ):
                topic = m.get("content")
                break
        if topic:
            return f"{topic} {message}", min(top_k + 3, 10), True
    return message, top_k, (is_followup or is_vague)


def retrieve_evidence(
    rag,
    search_query: str,
    top_k: int,
    is_followup: bool,
    allowed_files: list = None,
    blocked_files: list = None,
):
    """Single corrective step: search, retry once with raw query if empty."""
    results = rag.search(
        search_query,
        top_k=top_k,
        allowed_files=allowed_files,
        blocked_files=blocked_files,
    )
    if not results and is_followup:
        results = rag.search(
            " ".join(search_query.split()[-10:]),
            top_k=top_k,
            allowed_files=allowed_files,
            blocked_files=blocked_files,
        )
    if not results:
        return [], []
    threshold = 1.1 if is_followup else 0.85
    min_conf = 1.2 if is_followup else 0.80
    evidence = rag.select_evidence(results, threshold, min_conf)
    return evidence, rag.source_labels(evidence)


def answer(
    message: str,
    rag=None,
    history=None,
    use_rag: bool = True,
    use_web: bool = True,
    allowed_files: list = None,
    blocked_files: list = None,
) -> Dict:
    """Tool router returning {context, sources, search_query}.

    allowed_files scopes retrieval to one chat's documents (None = global
    corpus). blocked_files excludes other chats' uploads. Shared data/
    corpus stays visible to every chat.
    Does NOT call the LLM - app.py keeps that step so streaming still works.
    """
    history = history or []
    context: Optional[str] = None
    sources: List[str] = []
    search_query = message
    search_message = strip_format_request(message)

    if use_rag and rag is not None:
        evidence = []
        search_query, top_k, is_followup = build_search_query(
            search_message, history, rag, allowed_files, blocked_files
        )
        evidence, sources = retrieve_evidence(
            rag, search_query, top_k, is_followup, allowed_files, blocked_files
        )
        if evidence:
            context = rag.format_evidence(evidence)

    if use_web:
        try:
            from modules.search import (
                should_search,
                web_search,
                format_web_context,
                web_source_labels,
            )

            if should_search(message):
                web_result = web_search(message)
                web_ctx = format_web_context(web_result)
                if web_ctx:
                    context = (
                        f"Uploaded documents:\n{context}\n\nLive web search:\n{web_ctx}"
                        if context
                        else f"Live web search:\n{web_ctx}"
                    )
                    sources = list(
                        dict.fromkeys(sources + web_source_labels(web_result))
                    )
        except Exception as exc:
            logger.warning("[agent] web skipped: %s", exc)

    return {"context": context, "sources": sources, "search_query": search_query}
