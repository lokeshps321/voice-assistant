"""
Embeddings for the RAG vector store - local or Gemini, selectable.

EMBED_PROVIDER in .env chooses the backend:

  local  (default) - sentence-transformers on this machine. Free, unlimited,
                     fast, no network. This is the right default: Gemini's
                     free tier allows only 1000 embeddings PER DAY, and
                     indexing a textbook needs several thousand.
  gemini           - Gemini API embeddings. Higher quality (3072-dim, and
                     asymmetric taskType), but subject to that daily cap.

IMPORTANT: the two produce incompatible vectors (384-dim vs 3072-dim). Switching
providers requires rebuilding the Chroma store; they cannot be mixed.

--- Gemini backend notes ---

Implements LangChain's Embeddings interface (embed_documents / embed_query) so
it drops straight into Chroma(embedding_function=...).

Why not just use HuggingFace/MiniLM locally? Two reasons:
  1. No torch / sentence-transformers download (2.5GB of CUDA wheels).
  2. Gemini supports asymmetric embedding via taskType - documents are encoded
     with RETRIEVAL_DOCUMENT and questions with RETRIEVAL_QUERY. That mismatch
     is exactly what a Q&A/syllabus assistant needs, and a symmetric local
     model cannot express it.

The model ID is never hardcoded - it is resolved live (see providers.py).
"""

import os
import time
import logging
import threading
from collections import deque

import httpx
from langchain_core.embeddings import Embeddings

import config
from modules.providers import gemini_registry, GeminiRegistry

logger = logging.getLogger(__name__)

# Gemini accepts up to 100 items per batch call; stay under it for headroom.
BATCH_SIZE = 50
MAX_RETRIES = 8

# Free-tier quota is EmbedContentRequestsPerMinutePerUserPerProjectPerModel=100.
# CRITICAL: a batchEmbedContents call counts as ONE REQUEST PER ITEM, not one
# request total - so batching saves round-trips but no quota. We therefore
# meter by item count, not by call count. Override with GEMINI_EMBED_RPM
# (raise it on a paid tier).
# Kept below the documented 100 so bursts and retries stay inside the real
# server-side window - running right at the cap produced constant 429s.
EMBED_RPM = int(os.getenv("GEMINI_EMBED_RPM", "60"))

# Quota reserved exclusively for live user questions. Bulk indexing may never
# consume these, so a question asked while a large PDF is indexing still gets
# its embedding immediately instead of waiting out the minute window.
QUERY_RESERVE = int(os.getenv("GEMINI_EMBED_QUERY_RESERVE", "15"))

_embed_lock = threading.Lock()


class _RateLimiter:
    """
    Sliding-window limiter measured in request-units (= embedded items).

    Without this, indexing a large PDF burns the minute's quota in seconds,
    fails, and the periodic rescan restarts the same file from chunk zero -
    an infinite loop that never finishes the document.
    """

    def __init__(self, per_minute: int, reserve: int = 0):
        self.per_minute = max(1, per_minute)
        # Bulk work is capped below the real limit; the gap is the live-query
        # reserve.
        self.bulk_ceiling = max(1, self.per_minute - max(0, reserve))
        self._events = deque()  # timestamps of consumed units
        self._bulk_cooldown_until = 0.0
        self._lock = threading.Lock()

    def acquire(self, units: int, interactive: bool = False) -> None:
        """
        Block until `units` requests can be spent inside the window.

        interactive=True (a user's question) may draw on the full quota;
        bulk indexing is held to the lower ceiling so it cannot starve it.
        """
        ceiling = self.per_minute if interactive else self.bulk_ceiling
        # A request larger than its ceiling could never be admitted and would
        # spin forever - clamp it so the window drains and it proceeds.
        units = min(units, ceiling)
        while True:
            with self._lock:
                now = time.time()
                while self._events and now - self._events[0] >= 60.0:
                    self._events.popleft()

                # A cooldown from a bulk 429 holds back bulk work ONLY - a live
                # question must never wait out background indexing.
                cooling = (not interactive) and now < self._bulk_cooldown_until
                if not cooling and len(self._events) + units <= ceiling:
                    self._events.extend([now] * units)
                    return

                if cooling:
                    wait = self._bulk_cooldown_until - now
                elif self._events:
                    wait = 60.0 - (now - self._events[0]) + 0.25
                else:
                    # Nothing in the window yet - nothing to wait on.
                    wait = 0.5
            if not interactive:
                logger.info(
                    "[embeddings] rate limit: waiting %.0fs for quota window",
                    wait,
                )
            time.sleep(max(wait, 0.5))

    def penalise(self, seconds: float, interactive: bool = False) -> None:
        """
        Server told us to back off.

        A bulk rejection only pauses bulk work; poisoning the whole window
        would stall live questions behind background indexing.
        """
        with self._lock:
            if interactive:
                now = time.time() + max(0.0, seconds - 60.0)
                self._events = deque([now] * self.per_minute)
            else:
                self._bulk_cooldown_until = max(
                    self._bulk_cooldown_until, time.time() + max(1.0, seconds)
                )


_limiter = _RateLimiter(EMBED_RPM, reserve=QUERY_RESERVE)

# A batch must never be larger than the bulk quota ceiling, or it can never be
# admitted in a single minute window.
BATCH_SIZE = max(1, min(BATCH_SIZE, _limiter.bulk_ceiling))


def _retry_delay_from(resp) -> float:
    """Read Google's RetryInfo hint so we wait exactly as long as told."""
    try:
        for detail in resp.json().get("error", {}).get("details", []):
            if detail.get("@type", "").endswith("RetryInfo"):
                raw = str(detail.get("retryDelay", "")).rstrip("s")
                return float(raw)
    except Exception:
        pass
    return 0.0


class GeminiEmbeddings(Embeddings):
    """LangChain Embeddings implementation backed by the Gemini REST API."""

    _instance = None
    _model = None

    def __new__(cls):
        if cls._instance is None:
            with _embed_lock:
                if cls._instance is None:
                    cls._instance = super().__new__(cls)
        return cls._instance

    def __init__(self):
        if GeminiEmbeddings._model is None:
            GeminiEmbeddings._model = gemini_registry.pick("embed")
            logger.info(
                "[embeddings] using %s (auto-resolved)", GeminiEmbeddings._model
            )
        self.model = GeminiEmbeddings._model
        self.base_url = GeminiRegistry.BASE_URL

    # --- internals ------------------------------------------------------
    @property
    def _headers(self) -> dict:
        key = os.getenv("GEMINI_API_KEY", "").strip()
        if not key:
            raise RuntimeError("GEMINI_API_KEY is not set in .env")
        return {"x-goog-api-key": key, "Content-Type": "application/json"}

    def _post(
        self, endpoint: str, payload: dict, units: int = 1,
        interactive: bool = False,
    ) -> dict:
        """POST with quota metering and backoff on rate limits/transient errors."""
        url = f"{self.base_url}/models/{self.model}:{endpoint}"
        delay = 1.0
        last_error = None
        for attempt in range(MAX_RETRIES):
            try:
                # Spend quota before calling - blocks if the window is full.
                _limiter.acquire(units, interactive=interactive)
                resp = httpx.post(
                    url, headers=self._headers, json=payload, timeout=120
                )
                if resp.status_code == 200:
                    return resp.json()
                # 429 = rate limited, 5xx = transient upstream failure
                if resp.status_code == 429 or resp.status_code >= 500:
                    last_error = f"HTTP {resp.status_code}"
                    # Prefer the server's own RetryInfo over blind backoff.
                    hinted = _retry_delay_from(resp)
                    wait = hinted or delay
                    if resp.status_code == 429:
                        _limiter.penalise(wait, interactive=interactive)
                    logger.warning(
                        "[embeddings] %s, waiting %.0fs (attempt %d/%d)",
                        last_error,
                        wait,
                        attempt + 1,
                        MAX_RETRIES,
                    )
                    time.sleep(wait)
                    delay = min(delay * 2, 60)
                    continue
                # Anything else is a real error - fail loudly.
                raise RuntimeError(
                    f"Gemini embedding failed HTTP {resp.status_code}: "
                    f"{resp.text[:300]}"
                )
            except httpx.RequestError as exc:
                last_error = str(exc)
                logger.warning(
                    "[embeddings] network error %s, retrying in %.0fs",
                    exc,
                    delay,
                )
                time.sleep(delay)
                delay *= 2
        raise RuntimeError(
            f"Gemini embedding failed after {MAX_RETRIES} attempts: {last_error}"
        )

    # --- LangChain Embeddings interface ---------------------------------
    def embed_documents(self, texts) -> list:
        """Embed a list of document chunks (indexing side)."""
        texts = list(texts)
        vectors = []
        total = len(texts)

        for start in range(0, total, BATCH_SIZE):
            batch = texts[start : start + BATCH_SIZE]
            payload = {
                "requests": [
                    {
                        "model": f"models/{self.model}",
                        "content": {"parts": [{"text": text or " "}]},
                        "taskType": "RETRIEVAL_DOCUMENT",
                    }
                    for text in batch
                ]
            }
            data = self._post("batchEmbedContents", payload, units=len(batch))
            for item in data.get("embeddings", []):
                vectors.append(item["values"])

            done = min(start + BATCH_SIZE, total)
            if total > BATCH_SIZE:
                logger.info("[embeddings] embedded %d/%d chunks", done, total)

        if len(vectors) != total:
            raise RuntimeError(
                f"Gemini returned {len(vectors)} vectors for {total} chunks"
            )
        return vectors

    def embed_query(self, text: str) -> list:
        """Embed a single user question (retrieval side)."""
        payload = {
            "model": f"models/{self.model}",
            "content": {"parts": [{"text": text or " "}]},
            "taskType": "RETRIEVAL_QUERY",
        }
        # interactive=True: a live question must not queue behind indexing.
        data = self._post("embedContent", payload, interactive=True)
        return data["embedding"]["values"]


class LocalEmbeddings(Embeddings):
    """
    sentence-transformers embeddings running on this machine.

    No API, no quota, no rate limit. Vectors are L2-normalised so Chroma's
    cosine/L2 distances behave consistently with the previous setup.
    """

    _instance = None
    _model = None

    def __new__(cls):
        if cls._instance is None:
            with _embed_lock:
                if cls._instance is None:
                    cls._instance = super().__new__(cls)
        return cls._instance

    def __init__(self):
        if LocalEmbeddings._model is None:
            from sentence_transformers import SentenceTransformer

            name = config.EMBEDDING_MODEL
            device = "cpu"
            try:
                import torch

                if torch.cuda.is_available():
                    device = "cuda"
            except Exception:
                pass
            logger.info("[embeddings] loading %s locally on %s", name, device)
            LocalEmbeddings._model = SentenceTransformer(name, device=device)
            logger.info("[embeddings] local model ready")
        self.model_name = config.EMBEDDING_MODEL

    def embed_documents(self, texts) -> list:
        texts = [t or " " for t in texts]
        vectors = LocalEmbeddings._model.encode(
            texts,
            batch_size=32,
            normalize_embeddings=True,
            show_progress_bar=False,
            convert_to_numpy=True,
        )
        return [v.tolist() for v in vectors]

    def embed_query(self, text: str) -> list:
        vector = LocalEmbeddings._model.encode(
            text or " ", normalize_embeddings=True, convert_to_numpy=True
        )
        return vector.tolist()


# Global instance for easy access
_embeddings = None


def get_embeddings():
    """
    Get or create the embeddings singleton for the configured provider.

    EMBED_PROVIDER=local (default) or gemini.
    """
    global _embeddings
    if _embeddings is None:
        provider = os.getenv("EMBED_PROVIDER", "local").strip().lower()
        if provider == "gemini":
            _embeddings = GeminiEmbeddings()
        else:
            _embeddings = LocalEmbeddings()
    return _embeddings


def embedding_info() -> dict:
    """Describe the active embedding backend (for /health and /models)."""
    engine = get_embeddings()
    if isinstance(engine, GeminiEmbeddings):
        return {"provider": "gemini", "model": engine.model}
    return {"provider": "local", "model": engine.model_name}
