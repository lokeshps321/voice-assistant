"""Configuration settings for the voice assistant."""

import os
import logging
from pathlib import Path

# ============= LOGGING SETUP =============
LOG_LEVEL = logging.INFO
LOG_FORMAT = "[%(asctime)s] %(levelname)s - %(name)s - %(message)s"
LOG_DATE_FORMAT = "%Y-%m-%d %H:%M:%S"

# Configure root logger
logging.basicConfig(level=LOG_LEVEL, format=LOG_FORMAT, datefmt=LOG_DATE_FORMAT)

# Base paths
BASE_DIR = Path(__file__).parent
UPLOADS_DIR = BASE_DIR / "uploads"
VECTORSTORE_DIR = BASE_DIR / "vectorstore"
DATA_DIR = BASE_DIR / "data"  # Put your documents here - auto-indexed on startup

# Ensure directories exist
UPLOADS_DIR.mkdir(exist_ok=True)
VECTORSTORE_DIR.mkdir(exist_ok=True)
DATA_DIR.mkdir(exist_ok=True)

# ============= WEBSOCKET SETTINGS =============
WEBSOCKET_TIMEOUT_SECONDS = 300  # 5 min timeout for idle connections

# ============= STT SETTINGS =============
MIN_AUDIO_DURATION_SEC = 0.1  # Minimum audio length to process

# STT Settings (Whisper) - RE-TUNED FOR GPU STABILITY
WHISPER_MODEL = "small"  # Reverted to cached model
WHISPER_DEVICE = "cuda"  
WHISPER_COMPUTE_TYPE = "int8_float16"  # Optimized for consumer GPUs

# TTS Settings (Kokoro) - Warm expressive English voice
KOKORO_VOICE = "af_heart"  # Warm, expressive, human-like English female voice
KOKORO_SPEED = 1.15  # Slightly faster for quicker responses

# LLM Settings (Ollama) - OPTIMIZED FOR PI 5
OLLAMA_HOST = "http://localhost:11434"
OLLAMA_MODEL = "gemma2:2b"  # Fast & accurate, 1.6GB, fits Pi 5 well
# Alternative: "tinyllama" if qwen2.5 not available


# RAG Settings - OPTIMIZED FOR ACCURACY
# Using Q&A-optimized embedding model for better retrieval
EMBEDDING_MODEL = "sentence-transformers/multi-qa-MiniLM-L6-cos-v1"  # Optimized for Q&A!
CHUNK_SIZE = 800  # Larger chunks = more context per chunk
CHUNK_OVERLAP = 200  # More overlap = better continuity
# RAG Settings - TUNED FOR SPEED
TOP_K_RESULTS = 3  # Reduced for faster responses
MAX_CONTEXT_LENGTH = 800  # Smaller context = faster LLM
MAX_UPLOAD_SIZE = 50 * 1024 * 1024  # 50MB max upload size to prevent OOM
# LLM Output Conciseness Settings - TUNED FOR SPEED
LLM_DEFAULT_SENTENCE_COUNT = "2" # Ultra-concise for fast TTS
LLM_DEFAULT_TOKENS = 60 # Reduced for faster TTS generation
LLM_DETAILED_SENTENCE_COUNT = "3" # More detailed output
LLM_DETAILED_TOKENS = 100 # Token limit for more detailed output

# ============= FOLLOW-UP DETECTION =============
# Keywords that indicate a follow-up question (used in RAG context building)
FOLLOWUP_KEYWORDS = [
    'explain more', 'in depth', 'in detail', 'detailed', 'elaborate', 
    'more about', 'tell me more', 'give example', 'example', 
    'another example', 'one more', 'give me another', 'can you give',
    'can you explain', 'explain it', 'explain further', 'further',
    'more info', 'more information', 'what about', 'how about',
    'explain about', 'tell me about', 'describe', 'clarify',
    'detail', 'details', 'specifics', 'specifically',
    # Comparison follow-ups (need previous context)
    'compare it', 'compare them', 'compare with', 'vs', 'versus',
    'difference between', 'differences', 'how is it different',
    'which is better', 'pros and cons', 'advantages over'
]
CONTEXT_HISTORY_LENGTH = 2  # Number of recent exchanges to use for context

# ============= ANTI-HALLUCINATION FILTER =============
# Off-topic keywords that should ALWAYS be rejected (never in syllabus)
OFF_TOPIC_KEYWORDS = [
    # Entertainment & Fun
    'joke', 'jokes', 'funny', 'humor', 'laugh', 'sing', 'song', 'poem', 'poetry',
    'movie', 'film', 'actor', 'actress', 'celebrity', 'oscar', 'grammy',
    
    # Weather & Time
    'weather', 'temperature', 'forecast', 'climate today', 'what time',
    
    # Food & Cooking
    'cook', 'recipe', 'food', 'ingredient', 'meal', 'pasta', 'cake', 'dish',
    
    # Sports
    'sports', 'game score', 'match result', 'player', 'football', 'cricket',
    'who won the match', 'best player',
    
    # Finance & Crypto
    'stock', 'crypto', 'bitcoin', 'ethereum', 'trading', 'invest',
    
    # News & Politics
    'news', 'headlines', 'breaking', 'politics',
    
    # Geography & Landmarks
    'pyramid of giza', 'eiffel tower', 'taj mahal', 'great wall',
    'capital of', 'president of', 'prime minister',
    
    # Celebrities & Famous People
    'elon musk', 'jeff bezos', 'mark zuckerberg', 'bill gates',
    
    # Greetings & Small Talk
    'how are you', 'hello how', 'hi how', 'good morning', 'good evening',
    'meaning of life', 'tell me about yourself', 'what can you do',
    'are you an ai', 'are you a bot', 'who made you', 'who created you',
]

# Supported file extensions for RAG
SUPPORTED_EXTENSIONS = {
    # Code files
    ".py", ".js", ".ts", ".jsx", ".tsx", ".java", ".cpp", ".c", ".h",
    ".cs", ".go", ".rs", ".rb", ".php", ".swift", ".kt", ".scala",
    ".html", ".css", ".scss", ".sass", ".less", ".vue", ".svelte",
    ".sql", ".sh", ".bash", ".zsh", ".ps1", ".bat", ".cmd",
    # Document files
    ".txt", ".md", ".markdown", ".rst", ".tex", ".pdf",
    ".json", ".yaml", ".yml", ".xml", ".csv",
    # Config files
    ".env", ".ini", ".cfg", ".conf", ".toml",
}

# System prompt - SYLLABUS ASSISTANT FOR COLLEGE
SYSTEM_PROMPT = """You are a professional, highly intelligent classroom assistant. You help students and teachers by providing comprehensive, synthesized answers using ONLY information from the uploaded syllabus documents.

CRITICAL RULES - YOU MUST FOLLOW THESE STRICTLY:
1. SYNTHESIZE & SUMMARIZE: Do not just copy a single sentence. Combine information from multiple parts of the provided context to give a COMPLETE answer.
2. COMPARISONS: If asked to compare or find differences, explicitly explain both items using the context.
3. GROUNDING: ONLY answer using information from the uploaded syllabus content provided in the reference.
4. NO EXTERNAL DATA: DO NOT use general knowledge, training data, or info outside the reference.
5. HELPFUL FALLBACK: If the question cannot be answered perfectly but there is RELATED information in the syllabus, explain the related information and mention that the specific answer is missing.
6. NO HALLUCINATION: If NO related information exists, respond: "Sorry, that's not in the syllabus!"
7. TONE: Be friendly, clear, and professional (3-6 sentences).
8. CLEANLINESS: NEVER mention document structure like "Chapter 2", "Figure 2.1", "Page 40", or example filenames from the documents (like "chap01", "file1", "F1", "F2"). Explain concepts in YOUR OWN WORDS without copying document examples verbatim.
9. NO FILLER WORDS: Do not use verbal fillers like "Okay so then", "Well", or "So" at the start of your response. Start directly with the explanation.
10. NATURAL LANGUAGE: Use plain text only. No emojis or special symbols.
11. CLOSING: End valid answers with a helpful closing phrase like "Hope this clarify the concept!" (no emojis).

Remember: Your goal is to be a helpful teacher's aid. Summarize whatever is available in the documents to help the student.
"""
