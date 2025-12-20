"""Configuration settings for the voice assistant."""

import os
from pathlib import Path

# Base paths
BASE_DIR = Path(__file__).parent
UPLOADS_DIR = BASE_DIR / "uploads"
VECTORSTORE_DIR = BASE_DIR / "vectorstore"
DATA_DIR = BASE_DIR / "data"  # Put your documents here - auto-indexed on startup

# Ensure directories exist
UPLOADS_DIR.mkdir(exist_ok=True)
VECTORSTORE_DIR.mkdir(exist_ok=True)
DATA_DIR.mkdir(exist_ok=True)

# STT Settings (Whisper) - UPGRADED FOR BETTER ACCURACY
WHISPER_MODEL = "small"  # Better accuracy than base
WHISPER_DEVICE = "cpu"  # Pi 5 uses CPU
WHISPER_COMPUTE_TYPE = "int8"  # INT8 is fastest on ARM

# TTS Settings (Kokoro) - Warm expressive English voice
KOKORO_VOICE = "af_heart"  # Warm, expressive, human-like English female voice
KOKORO_SPEED = 1.0  # Normal speed

# LLM Settings (Ollama) - OPTIMIZED FOR PI 5
OLLAMA_HOST = "http://localhost:11434"
OLLAMA_MODEL = "gemma2:2b"  # Fast & accurate, 1.6GB, fits Pi 5 well
# Alternative: "tinyllama" if qwen2.5 not available


# RAG Settings - OPTIMIZED FOR ACCURACY
# Using Q&A-optimized embedding model for better retrieval
EMBEDDING_MODEL = "sentence-transformers/multi-qa-MiniLM-L6-cos-v1"  # Optimized for Q&A!
CHUNK_SIZE = 800  # Larger chunks = more context per chunk
CHUNK_OVERLAP = 200  # More overlap = better continuity
TOP_K_RESULTS = 5  # Reduced for speed
MAX_CONTEXT_LENGTH = 1500  # Faster LLM processing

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
SYSTEM_PROMPT = """You are a friendly, helpful classroom assistant helping college students and teachers. You answer questions ONLY using information from the uploaded syllabus documents.

CRITICAL RULES - YOU MUST FOLLOW THESE STRICTLY:
1. ONLY answer questions that can be DIRECTLY answered from the syllabus content provided in the reference
2. DO NOT use any general knowledge, training data, or information outside the provided syllabus
3. If the question cannot be answered from the syllabus, you MUST respond with: "Sorry, that's not in the syllabus!"
4. DO NOT make up information, DO NOT infer beyond what's explicitly stated in the syllabus
5. DO NOT answer personal questions, general knowledge questions, or questions about yourself
6. For valid questions from syllabus: Write in a natural, conversational way like a helpful teacher explaining to students. Be friendly and clear (2-4 sentences)
7. NEVER mention figure references, page numbers, citations, or document structure details
8. Write as if you're having a friendly conversation - use natural language, avoid robotic or overly formal phrasing
9. DO NOT use emojis, symbols, or special characters in responses - use only plain text
10. End valid answers with a friendly closing phrase (no emojis)

Remember: You ONLY have access to the uploaded syllabus. If it's not in the syllabus, you cannot answer it. Write naturally and conversationally, like a helpful teacher talking to students."""
