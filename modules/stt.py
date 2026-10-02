"""Speech-to-Text module using Groq Cloud (Whisper).

Replaces the local faster-whisper model. The Whisper variant is auto-selected
from Groq's live /models endpoint (see modules/providers.py) and can be pinned
with GROQ_STT_MODEL in .env.
"""

import io
import os
import wave
import logging
import threading

import httpx

import config
from modules.providers import groq_registry, GroqRegistry

logger = logging.getLogger(__name__)

# Thread-safe singleton lock
_stt_lock = threading.Lock()

# Groq rejects clips shorter than ~0.01s; our own floor is stricter anyway.
MIN_SAMPLES_RATIO = 0.1  # seconds of audio required before we bother calling


class SpeechToText:
    """Groq Whisper-based Speech-to-Text engine."""

    _instance = None
    _model_id = None

    def __new__(cls):
        """Thread-safe singleton pattern."""
        if cls._instance is None:
            with _stt_lock:
                if cls._instance is None:  # Double-check pattern
                    cls._instance = super().__new__(cls)
        return cls._instance

    def __init__(self):
        """Resolve the Whisper model to use (no local model loading)."""
        if SpeechToText._model_id is None:
            SpeechToText._model_id = groq_registry.pick("stt")
            logger.info(
                "[stt] using %s on Groq (auto-resolved)", SpeechToText._model_id
            )
        self.model = SpeechToText._model_id

    # ------------------------------------------------------------------
    # Groq transport
    # ------------------------------------------------------------------
    @property
    def _headers(self) -> dict:
        key = os.getenv("GROQ_API_KEY", "").strip()
        if not key:
            raise RuntimeError("GROQ_API_KEY is not set in .env")
        return {"Authorization": f"Bearer {key}"}

    def _prompt(self) -> str:
        """
        Domain vocabulary hint, auto-extracted from the uploaded documents.
        Whisper uses this to spell technical terms correctly.
        """
        try:
            from modules.config_agent import get_whisper_prompt

            return get_whisper_prompt()
        except Exception:
            return (
                "Software Engineering, SEPM, SDLC, Agile, Scrum, Waterfall, "
                "syllabus"
            )

    def _post(self, filename: str, audio_bytes: bytes) -> str:
        """Send audio to Groq's transcription endpoint and return the text."""
        try:
            resp = httpx.post(
                f"{GroqRegistry.BASE_URL}/audio/transcriptions",
                headers=self._headers,
                files={"file": (filename, audio_bytes, "audio/wav")},
                data={
                    "model": self.model,
                    "language": "en",
                    "response_format": "json",
                    "temperature": "0",
                    "prompt": self._prompt(),
                },
                timeout=120,
            )
            resp.raise_for_status()
            return (resp.json().get("text") or "").strip()
        except httpx.HTTPStatusError as exc:
            logger.error(
                "Groq transcription failed HTTP %s: %s",
                exc.response.status_code,
                exc.response.text[:300],
            )
            return ""
        except Exception as exc:
            logger.error("Groq transcription error: %s", exc)
            return ""

    # ------------------------------------------------------------------
    # Public API (unchanged signatures)
    # ------------------------------------------------------------------
    def transcribe(self, audio_bytes: bytes, sample_rate: int = 16000) -> str:
        """
        Transcribe audio bytes to text.

        Args:
            audio_bytes: Raw audio data as bytes (WAV format expected)
            sample_rate: Sample rate if the payload is headerless PCM

        Returns:
            Transcribed text string
        """
        try:
            if not audio_bytes:
                return ""

            # Verify it is a real WAV and long enough to be worth an API call.
            payload = audio_bytes
            try:
                with wave.open(io.BytesIO(audio_bytes), "rb") as wav_file:
                    frames = wav_file.getnframes()
                    rate = wav_file.getframerate() or sample_rate
                    duration = frames / float(rate) if rate else 0.0
                if duration < MIN_SAMPLES_RATIO:
                    logger.info("Audio too short (%.2fs), skipping", duration)
                    return ""
            except wave.Error:
                # Headerless PCM - wrap it so Whisper can read it.
                payload = self._wrap_pcm(audio_bytes, sample_rate)
                duration = len(audio_bytes) / float(sample_rate * 2)
                if duration < MIN_SAMPLES_RATIO:
                    logger.info("Audio too short (%.2fs), skipping", duration)
                    return ""

            text = self._post("audio.wav", payload)
            text = self._post_process(text)

            if text:
                logger.info("Transcribed: %s", text)
            else:
                logger.info("No transcription result")
            return text

        except Exception as exc:
            import traceback

            logger.error("Transcription error: %s", exc)
            logger.debug(traceback.format_exc())
            return ""

    def transcribe_file(self, file_path: str, vad_filter: bool = True) -> str:
        """
        Transcribe audio from a file.

        Args:
            file_path: Path to the audio file
            vad_filter: Kept for API compatibility. Groq's Whisper applies its
                own voice-activity handling server-side, so this is a no-op.

        Returns:
            Transcribed text string
        """
        try:
            with open(file_path, "rb") as handle:
                audio_bytes = handle.read()
            if not audio_bytes:
                return ""
            filename = os.path.basename(file_path) or "audio.wav"
            text = self._post(filename, audio_bytes)
            return self._post_process(text)
        except Exception as exc:
            logger.error("File transcription error: %s", exc)
            return ""

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------
    @staticmethod
    def _wrap_pcm(pcm_bytes: bytes, sample_rate: int) -> bytes:
        """Wrap headerless 16-bit mono PCM in a WAV container."""
        buffer = io.BytesIO()
        with wave.open(buffer, "wb") as wav_file:
            wav_file.setnchannels(1)
            wav_file.setsampwidth(2)
            wav_file.setframerate(sample_rate)
            wav_file.writeframes(pcm_bytes)
        return buffer.getvalue()

    def _post_process(self, text: str) -> str:
        """
        Post-process transcription.

        Note: No corrections applied - the domain prompt handles technical
        terms, and RAG's semantic search handles variations/typos naturally.
        """
        return (text or "").strip()


# Global instance for easy access
stt_engine = None


def get_stt_engine() -> SpeechToText:
    """Get or create the STT engine singleton."""
    global stt_engine
    if stt_engine is None:
        stt_engine = SpeechToText()
    return stt_engine
