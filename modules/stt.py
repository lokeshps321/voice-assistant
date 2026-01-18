"""Speech-to-Text module using faster-whisper."""

import io
import re
import numpy as np
import time
import threading
from faster_whisper import WhisperModel
import config

# Thread-safe singleton lock
_stt_lock = threading.Lock()


class SpeechToText:
    """Whisper-based Speech-to-Text engine."""
    
    _instance = None
    _model = None
    
    def __new__(cls):
        """Thread-safe singleton pattern for model loading efficiency."""
        if cls._instance is None:
            with _stt_lock:
                if cls._instance is None:  # Double-check pattern
                    cls._instance = super().__new__(cls)
        return cls._instance
    
    def __init__(self):
        """Initialize the Whisper model."""
        if SpeechToText._model is None:
            print(f"[INFO] Loading Whisper {config.WHISPER_MODEL} model on {config.WHISPER_DEVICE} ({config.WHISPER_COMPUTE_TYPE})...")
                
            SpeechToText._model = WhisperModel(
                config.WHISPER_MODEL,
                device=config.WHISPER_DEVICE,
                compute_type=config.WHISPER_COMPUTE_TYPE
            )
            print(f"[OK] Whisper model loaded (Device: {SpeechToText._model.model.device})")
    
    def transcribe(self, audio_bytes: bytes, sample_rate: int = 16000) -> str:
        """
        Transcribe audio bytes to text.
        
        Args:
            audio_bytes: Raw audio data as bytes (WAV format expected)
            sample_rate: Sample rate of the audio (default 16000 Hz)
            
        Returns:
            Transcribed text string
        """
        try:
            import wave
            import io
            
            # Try to read as WAV file first
            try:
                wav_io = io.BytesIO(audio_bytes)
                with wave.open(wav_io, 'rb') as wav_file:
                    frames = wav_file.getnframes()
                    sample_rate = wav_file.getframerate()
                    audio_data = wav_file.readframes(frames)
                    
                # Convert to numpy array
                audio_array = np.frombuffer(audio_data, dtype=np.int16).astype(np.float32) / 32768.0
            except Exception:
                # If not WAV, try direct conversion (assuming raw PCM)
                audio_array = np.frombuffer(audio_bytes, dtype=np.int16).astype(np.float32) / 32768.0
            
            # Check if audio is too short or empty
            if len(audio_array) < sample_rate * 0.1:  # Less than 0.1 seconds
                print("Audio too short or empty")
                return ""
            
            # Transcribe with initial prompt for better accuracy on technical terms
            segments, info = self._model.transcribe(
                audio_array,
                beam_size=5,
                language="en",
                initial_prompt="Software Engineering, SEPM, SDLC, CMM, CMMI, Agile, Scrum, Waterfall, requirements, deployment, testing, BCS501, syllabus, college, student, teacher",
                vad_filter=True,  # Voice activity detection
                vad_parameters=dict(
                    min_silence_duration_ms=500,
                    speech_pad_ms=200
                )
            )
            
            # Combine all segments
            text_parts = []
            seg_start = time.perf_counter()
            for i, segment in enumerate(segments):
                segment_text = segment.text.strip()
                if segment_text:
                    text_parts.append(segment_text)
            
            text = " ".join(text_parts)
            
            # Post-processing: Fix common transcription errors
            text = self._post_process(text)
            
            result = text.strip()
            
            # Log for debugging
            if result:
                print(f"Transcribed: {result}")
            else:
                print("No transcription result")
            
            return result
            
        except Exception as e:
            import traceback
            print(f"Transcription error: {e}")
            print(traceback.format_exc())
            return ""
    
    def _post_process(self, text: str) -> str:
        """
        Fix common transcription errors.
        """
        # Common corrections (case-insensitive)
        corrections = {
            # Technical terms
            "icpm": "SEPM",
            "s e p m": "SEPM",
            "s d l c": "SDLC",
            "c m m": "CMM",
            "c m m i": "CMMI",
            # Aadhar Card variations
            "haadhar": "Aadhar",
            "addar": "Aadhar",
            "adar": "Aadhar",
            "aadar": "Aadhar",
            "curd": "Card",
            "aadhar curd": "Aadhar Card",
            "haadhar curd": "Aadhar Card",
            # Voter ID variations
            "motes": "notes",
            "other card": "Voter ID",
            "other cut": "Voter ID",
            "voting card": "Voter ID",
            "voter card": "Voter ID",
            # Software terms
            "water fall": "Waterfall",
            "spiral modal": "spiral model",
            "agi": "Agile",
            # V-Model variations
            "remodel": "V-Model",
            "b-vodal": "V-Model",
            "v modal": "V-Model",
            "b model": "V-Model",
            "be model": "V-Model",
            # XP / Extreme Programming
            "extreme lead": "Streamlit",
            "extreme leaving": "Extreme Programming",
            "extreme living": "Extreme Programming",
            "stream lit": "Streamlit",
            "stream lead": "Streamlit",
            "x p": "XP",
            "crumb": "Scrum",
        }
        
        result = text
        for wrong, correct in corrections.items():
            pattern = re.compile(re.escape(wrong), re.IGNORECASE)
            result = pattern.sub(correct, result)
        
        return result
    
    def transcribe_file(self, file_path: str) -> str:
        """
        Transcribe audio from a file.
        
        Args:
            file_path: Path to the audio file
            
        Returns:
            Transcribed text string
        """
        try:
            seg_start = time.perf_counter()
            segments, info = self._model.transcribe(
                file_path,
                beam_size=1,
                language="en",
                vad_filter=True
            )
            
            text_parts = []
            for segment in segments:
                text_parts.append(segment.text.strip())
            
            text = " ".join(text_parts)
            return text.strip()
            
        except Exception as e:
            print(f"File transcription error: {e}")
            return ""


# Global instance for easy access
stt_engine = None

def get_stt_engine() -> SpeechToText:
    """Get or create the STT engine singleton."""
    global stt_engine
    if stt_engine is None:
        stt_engine = SpeechToText()
    return stt_engine
