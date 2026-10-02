"""
Dynamic model discovery for cloud providers (Groq + Google Gemini).

NOTHING IS HARDCODED. Every model ID used by this application is resolved at
runtime by querying the provider's live /models endpoint and ranking the
results by capability. If a provider adds a better model or retires an old
one, this app follows automatically without a code change.

An explicit pin via .env (GROQ_LLM_MODEL, GEMINI_TTS_MODEL, ...) always wins,
but pins are empty by default.
"""

import os
import re
import time
import threading
import logging

import httpx

logger = logging.getLogger(__name__)

# How long a fetched model catalogue stays fresh before we re-query (seconds).
CATALOGUE_TTL = 3600

_registry_lock = threading.Lock()


class ProviderError(RuntimeError):
    """Raised when a provider cannot be reached or exposes no usable model."""


def _param_size(model_id: str) -> float:
    """
    Extract a parameter count from a model ID so bigger models outrank smaller
    ones ('gpt-oss-120b' -> 120.0, 'llama-3.1-8b' -> 8.0).

    This is a generic heuristic over the ID string, NOT a hardcoded preference
    list - a future 'foo-400b' would automatically win.
    """
    matches = re.findall(r"(\d+(?:\.\d+)?)\s*b\b", model_id.lower())
    return max((float(m) for m in matches), default=0.0)


def _version_of(model_id: str) -> float:
    """Extract a version number ('gemini-3.1-flash-tts' -> 3.1) for ranking."""
    match = re.search(r"(\d+(?:\.\d+)?)", model_id)
    return float(match.group(1)) if match else 0.0


class _BaseRegistry:
    """Shared caching/selection machinery for a provider's model catalogue."""

    name = "provider"

    def __init__(self):
        self._models = []
        self._fetched_at = 0.0
        self._lock = threading.Lock()

    # --- to be implemented by subclasses -------------------------------
    def _fetch(self) -> list:
        raise NotImplementedError

    # --- public API -----------------------------------------------------
    def models(self, force: bool = False) -> list:
        """Return the cached catalogue, refreshing it when stale."""
        with self._lock:
            fresh = (time.time() - self._fetched_at) < CATALOGUE_TTL
            if self._models and fresh and not force:
                return self._models
            try:
                self._models = self._fetch()
                self._fetched_at = time.time()
                logger.info(
                    "[%s] discovered %d models", self.name, len(self._models)
                )
            except Exception as exc:
                if self._models:
                    # Serve the last known-good catalogue rather than crash.
                    logger.warning(
                        "[%s] refresh failed (%s), using cached catalogue",
                        self.name,
                        exc,
                    )
                    return self._models
                raise ProviderError(
                    f"{self.name}: could not fetch model list - {exc}"
                ) from exc
            return self._models

    def pick(self, role: str, force: bool = False) -> str:
        """
        Resolve the best live model for a role.

        An env pin (e.g. GROQ_LLM_MODEL) short-circuits the ranking.
        """
        pin = os.getenv(self.PINS[role], "").strip()
        if pin:
            logger.info("[%s] %s pinned to %s", self.name, role, pin)
            return pin

        candidates = [m for m in self.models(force=force) if self.FILTERS[role](m)]
        if not candidates:
            raise ProviderError(
                f"{self.name}: no live model supports role '{role}'. "
                f"Saw: {[m['id'] for m in self.models()]}"
            )
        best = max(candidates, key=self.RANKERS[role])
        logger.info(
            "[%s] %s -> %s (auto-selected from %d candidates)",
            self.name,
            role,
            best["id"],
            len(candidates),
        )
        return best["id"]


class GroqRegistry(_BaseRegistry):
    """Live catalogue for api.groq.com - provides chat (LLM) and STT."""

    name = "groq"
    BASE_URL = "https://api.groq.com/openai/v1"

    PINS = {
        "chat": "GROQ_LLM_MODEL",
        "stt": "GROQ_STT_MODEL",
        "tts": "GROQ_TTS_MODEL",
    }

    FILTERS = {
        # Text-in / text-out, excluding the prompt-guard classifier models
        # which are content filters, not conversational models.
        "chat": lambda m: (
            "text" in m["in_mods"]
            and "text" in m["out_mods"]
            and "guard" not in m["id"].lower()
        ),
        # Anything that emits a transcription.
        "stt": lambda m: "transcription" in m["out_mods"],
        # Anything that emits audio.
        "tts": lambda m: "speech" in m["out_mods"],
    }

    RANKERS = {
        # Widest context, then longest answer, then biggest parameter count.
        "chat": lambda m: (m["ctx"], m["max_out"], _param_size(m["id"])),
        # 'turbo' variants are markedly faster at equal accuracy.
        "stt": lambda m: ("turbo" in m["id"].lower(), m["ctx"]),
        # Prefer an English voice model for an English assistant.
        "tts": lambda m: ("english" in m["id"].lower(), m["ctx"]),
    }

    def _fetch(self) -> list:
        key = os.getenv("GROQ_API_KEY", "").strip()
        if not key:
            raise ProviderError("GROQ_API_KEY is not set in .env")
        resp = httpx.get(
            f"{self.BASE_URL}/models",
            headers={"Authorization": f"Bearer {key}"},
            timeout=20,
        )
        resp.raise_for_status()
        out = []
        for m in resp.json().get("data", []):
            if not m.get("active", True):
                continue
            out.append(
                {
                    "id": m["id"],
                    "ctx": m.get("context_window") or 0,
                    "max_out": m.get("max_completion_tokens") or 0,
                    "in_mods": m.get("input_modalities") or ["text"],
                    "out_mods": m.get("output_modalities") or ["text"],
                    "owned_by": m.get("owned_by", ""),
                    # Declared capabilities, e.g. ["tools", "json_mode",
                    # "reasoning"]. Used to decide whether to send
                    # reasoning_effort - see modules/llm.py.
                    "features": m.get("supported_features") or [],
                }
            )
        return out


class GeminiRegistry(_BaseRegistry):
    """Live catalogue for Google AI Studio - provides embeddings and TTS."""

    name = "gemini"
    BASE_URL = "https://generativelanguage.googleapis.com/v1beta"

    PINS = {
        "embed": "GEMINI_EMBED_MODEL",
        "tts": "GEMINI_TTS_MODEL",
        "search": "GEMINI_SEARCH_MODEL",
    }

    FILTERS = {
        "embed": lambda m: "embedContent" in m["methods"],
        # TTS models that answer a normal request/response call. The
        # 'native-audio' models only speak bidiGenerateContent (live
        # websocket streaming), which this app does not use.
        "tts": lambda m: (
            "tts" in m["id"].lower() and "generateContent" in m["methods"]
        ),
        "search": lambda m: (
            "generateContent" in m["methods"]
            and "embed" not in m["id"].lower()
            and "tts" not in m["id"].lower()
            and "image" not in m["id"].lower()
        ),
    }

    RANKERS = {
        # Stable beats preview; then the largest input window wins.
        "embed": lambda m: (
            "preview" not in m["id"].lower(),
            m["input_limit"],
            _version_of(m["id"]),
        ),
        # Newest generation first, preferring the low-latency 'flash' tier.
        "tts": lambda m: (
            _version_of(m["id"]),
            "flash" in m["id"].lower(),
        ),
        "search": lambda m: (
            "flash" in m["id"].lower(),
            "lite" in m["id"].lower(),
            _version_of(m["id"]),
        ),
    }

    def _fetch(self) -> list:
        key = os.getenv("GEMINI_API_KEY", "").strip()
        if not key:
            raise ProviderError("GEMINI_API_KEY is not set in .env")
        resp = httpx.get(
            f"{self.BASE_URL}/models",
            headers={"x-goog-api-key": key},
            params={"pageSize": 200},
            timeout=20,
        )
        resp.raise_for_status()
        out = []
        for m in resp.json().get("models", []):
            out.append(
                {
                    "id": m["name"].replace("models/", ""),
                    "methods": m.get("supportedGenerationMethods", []),
                    "input_limit": m.get("inputTokenLimit") or 0,
                    "output_limit": m.get("outputTokenLimit") or 0,
                    "display": m.get("displayName", ""),
                }
            )
        return out


# --- module-level singletons ------------------------------------------------
groq_registry = GroqRegistry()
gemini_registry = GeminiRegistry()


def resolved_models(force: bool = False) -> dict:
    """
    Resolve every role at once. Used by /health and /models so the UI can show
    exactly which live models are in play. Failures are reported per-role
    instead of taking the whole response down.
    """
    roles = {
        "llm": (groq_registry, "chat"),
        "stt": (groq_registry, "stt"),
        "embedding": (gemini_registry, "embed"),
        "tts": (gemini_registry, "tts"),
    }
    out = {}
    for label, (registry, role) in roles.items():
        try:
            out[label] = {
                "provider": registry.name,
                "model": registry.pick(role, force=force),
                "status": "ok",
            }
        except Exception as exc:
            out[label] = {
                "provider": registry.name,
                "model": None,
                "status": "error",
                "error": str(exc),
            }
    return out
