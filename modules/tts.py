"""Text-to-Speech module - cross-provider, auto-selecting.

Replaces the local Kokoro 82M pipeline. TWO cloud backends are supported and
the working one is chosen at runtime:

  1. Groq (canopylabs/orpheus-*) - preferred: much faster and a far more
     generous free tier. Requires a ONE-TIME terms acceptance in the Groq
     console before the API will serve it.
  2. Google Gemini (gemini-*-tts) - fallback. Works immediately but the free
     tier allows only ~10 requests PER DAY, which is too little for regular
     voice use.

At startup we probe Groq with a tiny request. If it answers, Groq is used; if
it reports that terms are unaccepted (or anything else fails), we silently
fall back to Gemini. Accepting the terms is therefore all that is needed to
switch providers - no code or config change.

Set TTS_PROVIDER=groq|gemini in .env to force one and skip the probe.

Gemini returns RAW PCM (audio/L16) with no container and Groq returns a WAV;
both are normalised to (pcm, sample_rate) internally and wrapped in a single
WAV at the end - the browser's <audio> element cannot play headerless PCM.
"""

import io
import os
import re
import wave
import base64
import random
import logging
import threading
from concurrent.futures import ThreadPoolExecutor

import httpx

import config
from modules.providers import (
    gemini_registry,
    groq_registry,
    GeminiRegistry,
    GroqRegistry,
)

logger = logging.getLogger(__name__)

# Thread-safe singleton lock
_tts_lock = threading.Lock()

# Gemini's prebuilt voice roster. These are NOT exposed by any list endpoint -
# unlike every model ID in this app, they cannot be discovered at runtime, so
# they are enumerated here. Verified against the speechConfig API.
PREBUILT_VOICES = [
    "Kore",  # Firm, clear - default
    "Aoede",  # Breezy
    "Leda",  # Youthful
    "Zephyr",  # Bright
    "Autonoe",  # Bright
    "Callirrhoe",  # Easy-going
    "Despina",  # Smooth
    "Erinome",  # Clear
    "Laomedeia",  # Upbeat
    "Puck",  # Upbeat
    "Charon",  # Informative
    "Fenrir",  # Excitable
    "Orus",  # Firm
    "Iapetus",  # Clear
    "Umbriel",  # Easy-going
    "Algieba",  # Smooth
    "Algenib",  # Gravelly
    "Rasalgethi",  # Informative
    "Achernar",  # Soft
    "Schedar",  # Even
    "Gacrux",  # Mature
    "Sadaltager",  # Knowledgeable
]

# Orpheus voice roster (Groq). Like Gemini's, these are not exposed by any
# list endpoint - they come from Groq's error messages/docs. Updated Sep 2026:
# autumn, diana, hannah, austin, daniel, troy.
ORPHEUS_VOICES = [
    "autumn",  # Warm, conversational - default
    "diana",
    "hannah",
    "austin",
    "daniel",
    "troy",
]

# Legacy voice IDs shipped in earlier builds. Map them forward so saved UI
# selections do not 400 against the current roster.
_LEGACY_GROQ_VOICES = {
    "tara": "autumn",
    "leah": "diana",
    "jess": "hannah",
    "leo": "austin",
    "dan": "daniel",
    "mia": "diana",
    "zac": "troy",
    "zoe": "hannah",
}

DEFAULT_VOICE = "Kore"
DEFAULT_GROQ_VOICE = "autumn"
FALLBACK_SAMPLE_RATE = 24000

# Gemini TTS generates at roughly half real-time, so a paragraph-length answer
# synthesized in one call takes ~2 minutes. Splitting it and synthesizing the
# pieces concurrently turns that into seconds. Measured: 4 parallel calls
# complete in the time of the slowest single call, with no rate limiting.
# Chunk size is a quota lever: every span is one billable request against a
# ~10 req/day/model free tier, so spans are kept large enough that one spoken
# answer costs ~2 requests instead of ~9.
TTS_MAX_CHARS = int(os.getenv("TTS_CHUNK_CHARS", "450"))
TTS_CONCURRENCY = int(os.getenv("TTS_CONCURRENCY", "4"))
# Cap what gets voiced per answer at a sentence boundary. A 1400-char answer
# would otherwise burn a whole day of free quota in one click.
TTS_SPEAK_MAX_CHARS = int(os.getenv("TTS_SPEAK_MAX_CHARS", "900"))


def _split_for_synthesis(text: str, max_chars: int = TTS_MAX_CHARS) -> list:
    """
    Break text into short, natural spans that can be voiced in parallel.

    Splits on sentence boundaries first; any sentence still longer than
    max_chars is broken at clause boundaries (commas/semicolons) so no single
    request dominates the total wall-clock time.
    """
    text = (text or "").strip()
    if not text:
        return []

    sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+", text) if s.strip()]

    chunks = []
    for sentence in sentences:
        if len(sentence) <= max_chars:
            chunks.append(sentence)
            continue
        # Too long - split on clause boundaries, keeping the punctuation.
        parts = re.split(r"(?<=[,;:])\s+", sentence)
        buffer = ""
        for part in parts:
            candidate = f"{buffer} {part}".strip() if buffer else part
            if len(candidate) <= max_chars:
                buffer = candidate
            else:
                if buffer:
                    chunks.append(buffer)
                buffer = part
        if buffer:
            chunks.append(buffer)

    return chunks


def _naturalize_text(text: str) -> str:
    """
    Add natural speech patterns like pauses and emphasis.
    Makes TTS output sound more human-like and conversational.
    NOTE: Filler words removed to match LLM's direct style.
    """
    if not text or len(text) < 20:
        return text

    # Don't modify certain phrases
    if text.startswith(("Sorry", "Hi!", "Hello", "Hi there")):
        return text

    # Split into sentences for processing
    sentences = text.split(". ")

    if len(sentences) >= 2:
        # Add thinking pause after first sentence (30% chance)
        if random.random() < 0.3:
            sentences[0] = sentences[0] + "..."

    text = ". ".join(sentences)

    # Clean up any double spaces or weird punctuation
    text = text.replace("..  ", "... ").replace("  ", " ")

    return text


def _sample_rate_from_mime(mime: str) -> int:
    """
    Pull the sample rate out of the mime type.

    Gemini is inconsistent across models - 'audio/L16;codec=pcm;rate=24000'
    from 2.5 vs 'audio/l16; rate=24000; channels=1' from 3.1 - so parse it
    rather than assuming a fixed rate.
    """
    match = re.search(r"rate=(\d+)", mime or "", re.IGNORECASE)
    return int(match.group(1)) if match else FALLBACK_SAMPLE_RATE


def _pcm_to_wav(pcm: bytes, sample_rate: int, channels: int = 1) -> bytes:
    """Wrap raw 16-bit PCM in a WAV container the browser can play."""
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as wav_file:
        wav_file.setnchannels(channels)
        wav_file.setsampwidth(2)  # 16-bit
        wav_file.setframerate(sample_rate)
        wav_file.writeframes(pcm)
    return buffer.getvalue()


class TextToSpeech:
    """Gemini-based Text-to-Speech engine."""

    _instance = None
    _model_id = None

    def __new__(cls):
        """Thread-safe singleton pattern."""
        if cls._instance is None:
            with _tts_lock:
                if cls._instance is None:  # Double-check pattern
                    cls._instance = super().__new__(cls)
        return cls._instance

    _provider = None

    def __init__(self):
        """Resolve which provider and model to use (no local model loading)."""
        if TextToSpeech._model_id is None:
            provider, model = self._resolve_backend()
            TextToSpeech._provider = provider
            TextToSpeech._model_id = model
            logger.info("[tts] using %s on %s (auto-resolved)", model, provider)
        self.provider = TextToSpeech._provider
        self.model = TextToSpeech._model_id
        if not hasattr(self, "_rotate_lock"):
            self._rotate_lock = threading.Lock()
            self._exhausted = set()
            self._last_error = ""

    # ------------------------------------------------------------------
    # Backend selection
    # ------------------------------------------------------------------
    @classmethod
    def _resolve_backend(cls):
        """
        Pick the best working TTS backend.

        Groq is preferred on speed and quota, but it refuses to serve until
        its model terms are accepted, so we probe before committing.
        """
        forced = os.getenv("TTS_PROVIDER", "").strip().lower()

        if forced in ("groq", "gemini"):
            registry = groq_registry if forced == "groq" else gemini_registry
            return forced, registry.pick("tts")

        # Auto: try Groq, fall back to Gemini.
        try:
            candidate = groq_registry.pick("tts")
            ok, reason = cls._probe_groq(candidate)
            if ok:
                return "groq", candidate
            logger.warning(
                "[tts] Groq model %s unavailable (%s) - falling back to Gemini. "
                "Accept the terms at https://console.groq.com/playground"
                "?model=%s to enable it.",
                candidate,
                reason,
                candidate,
            )
        except Exception as exc:
            logger.warning("[tts] Groq unavailable (%s), using Gemini", exc)

        return "gemini", gemini_registry.pick("tts")

    @staticmethod
    def _probe_groq(model: str):
        """Cheapest possible call to find out whether Groq will serve us."""
        key = os.getenv("GROQ_API_KEY", "").strip()
        if not key:
            return False, "no GROQ_API_KEY"
        try:
            resp = httpx.post(
                f"{GroqRegistry.BASE_URL}/audio/speech",
                headers={
                    "Authorization": f"Bearer {key}",
                    "Content-Type": "application/json",
                },
                json={
                    "model": model,
                    "input": "ok",
                    "voice": DEFAULT_GROQ_VOICE,
                    "response_format": "wav",
                },
                timeout=30,
            )
            if resp.status_code == 200 and resp.content[:4] == b"RIFF":
                return True, "ok"
            detail = ""
            try:
                detail = resp.json().get("error", {}).get("code") or resp.text[:120]
            except Exception:
                detail = resp.text[:120]
            return False, f"HTTP {resp.status_code}: {detail}"
        except Exception as exc:
            return False, str(exc)

    # ------------------------------------------------------------------
    # Transport
    # ------------------------------------------------------------------
    @property
    def _headers(self) -> dict:
        key = os.getenv("GEMINI_API_KEY", "").strip()
        if not key:
            raise RuntimeError("GEMINI_API_KEY is not set in .env")
        return {"x-goog-api-key": key, "Content-Type": "application/json"}

    def _groq_pcm(self, text: str, voice: str):
        """Synthesize one span on Groq. Returns (pcm_bytes, sample_rate)."""
        key = os.getenv("GROQ_API_KEY", "").strip()
        try:
            resp = httpx.post(
                f"{GroqRegistry.BASE_URL}/audio/speech",
                headers={
                    "Authorization": f"Bearer {key}",
                    "Content-Type": "application/json",
                },
                json={
                    "model": self.model,
                    "input": text,
                    "voice": voice,
                    "response_format": "wav",
                },
                timeout=120,
            )
            resp.raise_for_status()
            # Groq hands back a full WAV; unwrap it so spans can be joined.
            with wave.open(io.BytesIO(resp.content), "rb") as wav_file:
                rate = wav_file.getframerate()
                pcm = wav_file.readframes(wav_file.getnframes())
            return pcm, rate
        except Exception as exc:
            logger.error("Groq TTS error: %s", exc)
            return b"", FALLBACK_SAMPLE_RATE

    def synthesize(self, text: str, voice: str = None) -> bytes:
        """
        Convert text to speech audio.

        Long text is split into short spans and synthesized CONCURRENTLY, then
        joined back into a single WAV. Synthesizing a paragraph in one call
        takes minutes; this takes seconds.

        Args:
            text: Text to convert to speech
            voice: Voice to use (optional, uses config default)

        Returns:
            Audio data as WAV bytes (empty bytes on failure)
        """
        if not text or not text.strip():
            return b""

        text = text.strip()
        if len(text) > TTS_SPEAK_MAX_CHARS:
            # Voice the lead at a sentence boundary; the full answer stays
            # on screen. One long answer must not eat a day of free quota.
            cut = text[:TTS_SPEAK_MAX_CHARS]
            sentence_end = max(cut.rfind(". "), cut.rfind("! "), cut.rfind("? "))
            text = cut[: sentence_end + 1] if sentence_end > 200 else cut
            logger.info("[tts] voicing first %d of %d chars", len(text), len(text))

        roster = self.get_available_voices()
        default = DEFAULT_GROQ_VOICE if self.provider == "groq" else DEFAULT_VOICE
        voice = voice or config.TTS_VOICE
        if self.provider == "groq" and voice in _LEGACY_GROQ_VOICES:
            voice = _LEGACY_GROQ_VOICES[voice]
        if voice not in roster:
            # The UI may still hold a voice from the other provider.
            logger.warning("Unknown voice '%s', falling back to %s", voice, default)
            voice = default

        # Make speech sound more natural with pauses
        natural_text = _naturalize_text(text)
        chunks = _split_for_synthesis(natural_text)
        if not chunks:
            return b""

        if len(chunks) == 1:
            pcm, rate = self._synthesize_pcm(chunks[0], voice)
            return _pcm_to_wav(pcm, rate) if pcm else b""

        workers = min(TTS_CONCURRENCY, len(chunks))
        with ThreadPoolExecutor(max_workers=workers) as pool:
            # map preserves order, so the audio reassembles in reading order.
            results = list(pool.map(lambda c: self._synthesize_pcm(c, voice), chunks))

        pcm_parts = [pcm for pcm, _ in results if pcm]
        if not pcm_parts:
            return b""
        rate = next((r for pcm, r in results if pcm), FALLBACK_SAMPLE_RATE)

        if len(pcm_parts) * 2 < len(chunks):
            # More than half the spans failed - choppy half-audio is worse
            # than no audio. Fail cleanly so the UI can say why.
            logger.warning(
                "TTS: only %d/%d spans succeeded, refusing partial audio",
                len(pcm_parts),
                len(chunks),
            )
            if not getattr(self, "_last_error", ""):
                self._last_error = "error"
            return b""
        if len(pcm_parts) < len(chunks):
            logger.warning(
                "TTS: %d/%d spans failed, audio may skip",
                len(chunks) - len(pcm_parts),
                len(chunks),
            )
        return _pcm_to_wav(b"".join(pcm_parts), rate)

    def _gemini_candidates(self) -> list:
        """Gemini TTS models, best first, for daily-quota rotation."""
        try:
            models = [
                m for m in gemini_registry.models() if GeminiRegistry.FILTERS["tts"](m)
            ]
            models.sort(key=GeminiRegistry.RANKERS["tts"], reverse=True)
            return [m["id"] for m in models]
        except Exception:
            return [self.model]

    def _rotate_gemini_model(self) -> bool:
        """
        Move to the next Gemini TTS model after a quota rejection.

        Free-tier TTS quota is per-day PER MODEL, so when one is exhausted the
        next-ranked model usually still has budget. Thread-safe: parallel
        spans share one rotation so models are not skipped. Remembers
        exhausted models for the process lifetime and fails fast when all
        are used up instead of hammering dead endpoints.
        """
        with self._rotate_lock:
            self._exhausted.add(self.model)
            candidates = [
                m for m in self._gemini_candidates() if m not in self._exhausted
            ]
            if not candidates:
                logger.warning("[tts] all Gemini TTS models out of daily quota")
                return False
            nxt = candidates[0]
            logger.warning(
                "[tts] %s is out of daily quota, switching to %s",
                self.model,
                nxt,
            )
            TextToSpeech._model_id = nxt
            self.model = nxt
            return True

    def _synthesize_pcm(self, text: str, voice: str, _retries: int = 2):
        """Synthesize one short span. Returns (pcm_bytes, sample_rate)."""
        if self.provider == "groq":
            return self._groq_pcm(text, voice)
        with self._rotate_lock:
            if self.model in self._exhausted:
                fresh = [
                    m for m in self._gemini_candidates() if m not in self._exhausted
                ]
                if not fresh:
                    self._last_error = "quota"
                    return b"", FALLBACK_SAMPLE_RATE
                TextToSpeech._model_id = fresh[0]
                self.model = fresh[0]
        try:
            payload = {
                "contents": [{"parts": [{"text": text}]}],
                "generationConfig": {
                    "responseModalities": ["AUDIO"],
                    "speechConfig": {
                        "voiceConfig": {"prebuiltVoiceConfig": {"voiceName": voice}}
                    },
                },
            }

            resp = httpx.post(
                f"{GeminiRegistry.BASE_URL}/models/{self.model}:generateContent",
                headers=self._headers,
                json=payload,
                timeout=120,
            )
            resp.raise_for_status()
            data = resp.json()

            part = data["candidates"][0]["content"]["parts"][0]["inlineData"]
            pcm = base64.b64decode(part["data"])
            rate = _sample_rate_from_mime(part.get("mimeType", ""))

            return pcm, rate

        except httpx.HTTPStatusError as exc:
            if exc.response.status_code == 429 and _retries > 0:
                if self._rotate_gemini_model():
                    return self._synthesize_pcm(text, voice, _retries - 1)
                self._last_error = "quota"
            else:
                self._last_error = "error"
                logger.error(
                    "TTS failed HTTP %s: %s",
                    exc.response.status_code,
                    exc.response.text[:300],
                )
            return b"", FALLBACK_SAMPLE_RATE
        except (KeyError, IndexError) as exc:
            self._last_error = "error"
            logger.error("TTS returned no audio part: %s", exc)
            return b"", FALLBACK_SAMPLE_RATE
        except Exception as exc:
            self._last_error = "error"
            logger.error("TTS synthesis error: %s", exc)
            return b"", FALLBACK_SAMPLE_RATE

    def get_available_voices(self) -> list:
        """
        Get list of available voices for the ACTIVE provider.

        Returns:
            List of voice names
        """
        if self.provider == "groq":
            return list(ORPHEUS_VOICES)
        return list(PREBUILT_VOICES)

    def default_voice(self) -> str:
        """The default voice for the active provider."""
        if self.provider == "groq":
            return DEFAULT_GROQ_VOICE
        return (
            config.TTS_VOICE if config.TTS_VOICE in PREBUILT_VOICES else DEFAULT_VOICE
        )


# Global instance for easy access
tts_engine = None


def get_tts_engine() -> TextToSpeech:
    """Get or create the TTS engine singleton."""
    global tts_engine
    if tts_engine is None:
        tts_engine = TextToSpeech()
    return tts_engine
