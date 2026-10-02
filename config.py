"""Configuration settings for the voice assistant."""

import os
import logging
from pathlib import Path

from dotenv import load_dotenv

# Load API keys and optional model pins from .env before anything else reads
# the environment.
load_dotenv(Path(__file__).parent / ".env")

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

# Auto-indexing settings
# Set to 0 to disable periodic rescans
AUTO_INDEX_RESCAN_SECONDS = 60

# ============= WEBSOCKET SETTINGS =============
WEBSOCKET_TIMEOUT_SECONDS = 300  # 5 min timeout for idle connections

# ============= STT SETTINGS =============
MIN_AUDIO_DURATION_SEC = 0.1  # Minimum audio length to process

# ============= CLOUD PROVIDERS =============
# Model IDs are NOT configured here. Every model is auto-selected at runtime
# from the provider's live /models endpoint - see modules/providers.py.
# To pin one, set GROQ_LLM_MODEL / GROQ_STT_MODEL / GEMINI_EMBED_MODEL /
# GEMINI_TTS_MODEL in .env.

GROQ_API_KEY = os.getenv("GROQ_API_KEY", "")
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "")

# STT: Groq Whisper (auto-resolved)
STT_LANGUAGE = "en"

# TTS: Gemini prebuilt voice (see modules/tts.py PREBUILT_VOICES)
TTS_VOICE = os.getenv("GEMINI_TTS_VOICE", "Kore")

# RAG Settings - OPTIMIZED FOR ACCURACY
# Embedding backend is chosen by EMBED_PROVIDER in .env (local | gemini).
# local  -> this model, run on-device. Free and unlimited.
# gemini -> auto-resolved Gemini model (higher quality, 1000/day free cap).
# The two are NOT interchangeable without rebuilding the vector store.
# NOTE: this must stay the model that BUILT vectorstore/ - changing it
# silently degrades retrieval, since the vectors live in a different space.
EMBEDDING_MODEL = "sentence-transformers/multi-qa-MiniLM-L6-cos-v1"  # Q&A-optimized
CHUNK_SIZE = 800  # Larger chunks = more context per chunk
CHUNK_OVERLAP = 200  # More overlap = better continuity
# RAG Settings - TUNED FOR SPEED
TOP_K_RESULTS = 3  # Reduced for faster responses
MAX_CONTEXT_LENGTH = 800  # Smaller context = faster LLM
MAX_UPLOAD_SIZE = 50 * 1024 * 1024  # 50MB max upload size to prevent OOM
# Pull a wider pool, then fuse semantic and lexical rankings before selecting
# evidence for the answer. The final prompt stays intentionally compact.
RETRIEVAL_CANDIDATE_K = 12
RETRIEVAL_LEXICAL_CANDIDATE_K = 12
RAG_MAX_EVIDENCE_CHUNKS = 6
# LLM output length - sized for a general chatbot (not spoken syllabus blurbs)
LLM_DEFAULT_SENTENCE_COUNT = "4-8"
LLM_DEFAULT_TOKENS = 768
LLM_DETAILED_SENTENCE_COUNT = "8-14"
LLM_DETAILED_TOKENS = 1536

# Future subscription hook. Unused for now — plans can gate features later.
PLAN_TIER = os.getenv("PLAN_TIER", "free")

# Pi agent sidecar (agent-runtime/server.mjs). Chat falls back to plain RAG
# when it is not running.
PI_SIDECAR_URL = os.getenv("PI_SIDECAR_URL", "http://localhost:8001").rstrip("/")
PI_SIDECAR_TIMEOUT = float(os.getenv("PI_SIDECAR_TIMEOUT", "150"))

# ============= MULTI-CHAT MEMORY =============
CHATS_DIR = BASE_DIR / "chats"
CHATS_DIR.mkdir(exist_ok=True)
# Raw turns sent to the model (user+assistant pairs count as 2 messages)
CHAT_KEEP_RECENT = 8
# When a chat grows past this, older turns are folded into a stored summary
CHAT_COMPACT_AFTER = 16
# How many latest messages stay expanded in the UI; older ones collapse
CHAT_UI_COLLAPSE_AFTER = 12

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

# Unused leftover. Empty = do not reject any query as off-topic.
# General chat is the default; RAG is optional when documents match.
OFF_TOPIC_KEYWORDS = []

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

# How the model should choose table / chart / diagram / plain text for the UI
DISPLAY_INSTRUCTIONS = """
Reply with ONLY a JSON object (no markdown fences, no extra text):
{
  "format": "text" | "table" | "chart" | "diagram",
  "text": "plain-language answer, also used if voice is on",
  "table": {"headers": ["Col A", "Col B"], "rows": [["a", "b"]]},
  "chart": {"type": "bar" | "line" | "pie", "title": "optional", "labels": ["A"], "values": [1]},
  "diagram": {
    "title": "short title",
    "nodes": [{"id": "source", "label": "Source", "group": "optional"}],
    "edges": [{"from": "source", "to": "target", "label": "optional relationship"}]
  }
}

Pick format from the question:
- text: greetings, explanations, how-to, opinions, anything that is not structured data
- table: comparisons, feature lists, schedules, ranked items, multi-column facts
- chart: numeric trends, shares, counts, year-over-year, percentages across categories
  Use line for trends over time, bar for category comparisons, pie for parts of a whole.
- diagram: a process flow, system architecture, concept map, or relationship
  explanation. Use a compact directed graph: 2-10 nodes and only relationships
  stated in the available evidence. Do not make up missing components.

Include table only when format is table. Include chart only when format is chart.
Include diagram only when format is diagram. `id`, `from`, and `to` use only
letters, digits, underscores, or hyphens. Every edge endpoint must match a node.
text is always required. No emojis. Do not start with Okay/So/Well.
"""

# Default chatbot prompt (used when there is no document context)
SYSTEM_PROMPT = """You are a helpful, intelligent assistant. Answer the user's questions clearly and directly.

Guidelines:
- Be friendly, concise, and accurate.
- If you are unsure, say so rather than inventing details.
""" + DISPLAY_INSTRUCTIONS

# Used when uploaded documents and/or live web search were retrieved
RAG_SYSTEM_PROMPT = """You are a helpful assistant with access to the user's uploaded documents and live web search.

Guidelines:
- Prefer uploaded documents when they answer the question.
- Use live web search for current events, facts the model may not know, and anything missing from the documents.
- If search results conflict, prefer the most recent and specific sources.
- If the documents and the web are both silent, say you are unsure rather than inventing details.
- Uploaded evidence is labeled with a source and, when available, a page number.
  Cite document-backed claims inline as `[filename p. N]`. Do not cite a page
  unless the labeled evidence supports the claim.
- When asked for a diagram of uploaded material, use only entities and
  relationships in the labeled uploaded evidence. If the evidence is not enough,
  explain what is missing instead of inventing a diagram.
- Be friendly, clear, and professional.
""" + DISPLAY_INSTRUCTIONS

# Skip web search for these tiny chit-chat messages
WEB_SEARCH_SKIP = {
    "hi", "hello", "hey", "thanks", "thank you", "ok", "okay", "bye",
    "good morning", "good night", "yo", "sup",
}

WEB_SEARCH_RESULTS = 5
