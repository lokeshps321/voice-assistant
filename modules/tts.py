"""Text-to-Speech module using Kokoro 82M."""

import io
import random
import numpy as np
import soundfile as sf
from kokoro import KPipeline
import config


def _naturalize_text(text: str) -> str:
    """
    Add natural speech patterns like pauses, filler words, and emphasis.
    Makes TTS output sound more human-like and conversational.
    """
    if not text or len(text) < 20:
        return text
    
    # Don't modify certain phrases
    if text.startswith(("Sorry", "Hi!", "Hello", "Hi there")):
        return text
    
    # Starting fillers (more variety, 40% chance)
    start_fillers = [
        "Well, ", "So, ", "Alright, ", "Okay so, ", 
        "Hmm, ", "Let me explain... ", "Right, so ", ""
    ]
    
    if random.random() < 0.4:
        filler = random.choice(start_fillers)
        if filler:
            text = filler + text[0].lower() + text[1:]
    
    # Split into sentences for processing
    sentences = text.split('. ')
    
    if len(sentences) >= 2:
        # Add thinking pause after first sentence (50% chance)
        if random.random() < 0.5:
            sentences[0] = sentences[0] + "..."
        
        # Add connector between sentences (30% chance)
        connectors = [" And ", " Also, ", " Now, ", " "]
        if random.random() < 0.3 and len(sentences) > 1:
            connector = random.choice(connectors)
            sentences[1] = connector + sentences[1][0].lower() + sentences[1][1:] if sentences[1] else sentences[1]
    
    text = '. '.join(sentences)
    
    # Add emphasis to certain words (makes speech more expressive)
    emphasis_words = {
        'very': 'very',
        'really': 'really', 
        'important': 'important',
        'key': 'key'
    }
    
    # Clean up any double spaces or weird punctuation
    text = text.replace('..  ', '... ').replace('  ', ' ')
    
    return text


class TextToSpeech:
    """Kokoro-based Text-to-Speech engine."""
    
    _instance = None
    _pipeline = None
    
    def __new__(cls):
        """Singleton pattern for model loading efficiency."""
        if cls._instance is None:
            cls._instance = super().__new__(cls)
        return cls._instance
    
    def __init__(self):
        """Initialize the Kokoro TTS pipeline."""
        if TextToSpeech._pipeline is None:
            print("[INFO] Loading Kokoro TTS model...")
            try:
                TextToSpeech._pipeline = KPipeline(lang_code='a')
                print("[OK] Kokoro TTS model loaded")
            except Exception as e:
                print("[WARN] Error loading Kokoro TTS: {}".format(e))
                TextToSpeech._pipeline = None
    
    def synthesize(self, text: str, voice: str = None) -> bytes:
        """
        Convert text to speech audio.
        
        Args:
            text: Text to convert to speech
            voice: Voice to use (optional, uses config default)
            
        Returns:
            Audio data as WAV bytes
        """
        if self._pipeline is None:
            print("TTS pipeline not initialized")
            return b""
        
        voice = voice or config.KOKORO_VOICE
        
        try:
            # Make speech sound more natural with fillers and pauses
            natural_text = _naturalize_text(text)
            
            # Generate audio using Kokoro
            # The pipeline returns a generator of (graphemes, phonemes, audio) tuples
            audio_segments = []
            
            for gs, ps, audio in self._pipeline(natural_text, voice=voice, speed=config.KOKORO_SPEED):
                if audio is not None:
                    audio_segments.append(audio)
            
            if not audio_segments:
                return b""
            
            # Concatenate all audio segments
            full_audio = np.concatenate(audio_segments) if len(audio_segments) > 1 else audio_segments[0]
            
            # Convert to WAV bytes
            buffer = io.BytesIO()
            sf.write(buffer, full_audio, 24000, format='WAV')
            buffer.seek(0)
            return buffer.read()
            
        except Exception as e:
            print(f"TTS synthesis error: {e}")
            return b""
    
    def get_available_voices(self) -> list:
        """
        Get list of available voices.
        
        Returns:
            List of voice names
        """
        # Kokoro voice options - Indian/Hindi voices first for friendlier Indian accent
        return [
            # Indian/Hindi voices (Friendly, humanly, Indian accent)
            "hf_alpha",      # Hindi Female - Alpha (Recommended for Indian English)
            "hf_beta",       # Hindi Female - Beta
            "hm_omega",      # Hindi Male - Omega
            "hm_psi",        # Hindi Male - Psi
            # American English voices
            "af_heart",      # Warm, expressive female voice
            "af_bella",      # Clear female voice
            "af_nicole",     # Friendly female voice
            "af_sarah",      # Professional female voice
            "af_sky",        # Youthful female voice
            "am_adam",       # Clear male voice
            "am_michael",    # Professional male voice
            # British voices
            "bf_emma",       # British female voice
            "bf_isabella",   # British female voice
            "bm_george",     # British male voice
            "bm_lewis",      # British male voice
        ]


# Global instance for easy access
tts_engine = None

def get_tts_engine() -> TextToSpeech:
    """Get or create the TTS engine singleton."""
    global tts_engine
    if tts_engine is None:
        tts_engine = TextToSpeech()
    return tts_engine
