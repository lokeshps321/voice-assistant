# Voice Assistant - BMAD Risk Analysis Report
**Generated**: January 7, 2026  
**Project**: `/home/lokesh/voice-assistant`  
**Total LOC**: ~2,100 lines across 6 core Python files

---

## Executive Summary

The voice assistant is a **well-architected offline-first application** with solid fundamentals. However, there are several **security vulnerabilities**, **performance bottlenecks**, and **maintainability concerns** that should be addressed before production deployment.

| Risk Category | Severity | Count |
|--------------|----------|-------|
| 🔴 Security | Critical | 3 |
| 🟠 Performance | High | 4 |
| 🟡 Code Quality | Medium | 5 |
| 🔵 Architecture | Low | 3 |

---

## 🔴 Security Risks (Critical)

### 1. **Path Traversal Vulnerability** - `app.py:571`
```python
file_path = config.UPLOADS_DIR / file.filename  # ⚠️ Unsanitized!
```
**Risk**: Attacker can upload `../../../etc/passwd` to escape uploads directory.

**Fix**:
```python
from pathlib import Path
safe_name = Path(file.filename).name  # Strip directory components
file_path = config.UPLOADS_DIR / safe_name
```

---

### 2. **MD5 Hash for Content Integrity** - `rag.py:66`
```python
hasher = hashlib.md5()  # ⚠️ MD5 is cryptographically broken
```
**Risk**: MD5 collisions are trivial to generate. Not a security issue for deduplication, but signals weak security posture.

**Fix**: Use SHA-256:
```python
hasher = hashlib.sha256()
```

---

### 3. **No Rate Limiting on Endpoints** - `app.py`
All endpoints (`/chat`, `/upload`, `/transcribe`) have no rate limiting.

**Risk**: DoS attacks can exhaust GPU memory or CPU resources.

**Fix**: Add FastAPI rate limiting:
```python
from slowapi import Limiter
limiter = Limiter(key_func=get_remote_address)
app.state.limiter = limiter

@app.post("/chat")
@limiter.limit("10/minute")
async def chat(...):
```

---

## 🟠 Performance Risks (High)

### 1. **Synchronous Ollama Calls Block Event Loop** - `llm.py:147`
```python
response = ollama.chat(...)  # ⚠️ Blocking call in async context
```
**Risk**: Single slow LLM response blocks all other requests.

**Fix**: Use `asyncio.to_thread()`:
```python
response = await asyncio.to_thread(ollama.chat, model=self.model, messages=messages, options=options)
```

---

### 2. **Large Context Window for RAG** - `config.py:39`
```python
MAX_CONTEXT_LENGTH = 800  # But TOP_K_RESULTS = 3, so actual context can be 2400+ chars
```
**Risk**: With 3 results × 800 chars each = 2400+ tokens sent to LLM, slowing responses.

**Recommendation**: Reduce to `TOP_K_RESULTS = 2` for faster responses or implement context compression.

---

### 3. **Re-embedding on Every Search** - `rag.py:282`
Each search call re-embeds the query. For follow-up questions, the same query may be embedded multiple times.

**Fix**: Implement query embedding cache:
```python
@lru_cache(maxsize=100)
def embed_query(self, query: str) -> List[float]:
    return self._embeddings.embed_query(query)
```

---

### 4. **WebSocket Memory Leak** - `app.py:430-472`
```python
async def websocket_chat(websocket: WebSocket):
    await websocket.accept()
    try:
        while True:  # ⚠️ No timeout, connection lives forever
```
**Risk**: Abandoned WebSocket connections consume memory indefinitely.

**Fix**: Add connection timeout:
```python
import asyncio
try:
    data = await asyncio.wait_for(websocket.receive_json(), timeout=300)  # 5 min timeout
except asyncio.TimeoutError:
    await websocket.close()
```

---

## 🟡 Code Quality Issues (Medium)

### 1. **Duplicate Follow-up Detection Logic** - `app.py:216-222` and `app.py:325-331`
The same 30+ keyword list is duplicated across `/chat` and `/chat-stream` endpoints.

**Fix**: Extract to shared constant:
```python
FOLLOWUP_KEYWORDS = ['explain more', 'in depth', ...]  # In config.py
```

---

### 2. **Bare Except Clauses** - `rag.py:130`, `app.py:159`
```python
except:  # ⚠️ Catches everything including KeyboardInterrupt
    return False
```
**Fix**: Always specify exception types:
```python
except (ValueError, IOError) as e:
    logger.error(f"Error: {e}")
    return False
```

---

### 3. **Hardcoded Magic Numbers** - `stt.py:65`, `app.py:252`
```python
if len(audio_array) < sample_rate * 0.1:  # What is 0.1?
recent_context[-2:]  # Why 2?
```
**Fix**: Move to `config.py` as named constants:
```python
MIN_AUDIO_DURATION_SEC = 0.1
CONTEXT_HISTORY_LENGTH = 2
```

---

### 4. **No Logging Framework** - All files
Using `print()` statements instead of proper logging.

**Fix**: Use Python logging:
```python
import logging
logger = logging.getLogger(__name__)
logger.info("Starting Voice Assistant...")
```

---

### 5. **Global Mutable State** - All modules
```python
stt_engine = None  # Global mutable
llm_engine = None  # Global mutable
```
**Risk**: Race conditions in multi-threaded contexts.

**Fix**: Use proper dependency injection or thread-safe singletons.

---

## 🔵 Architecture Concerns (Low)

### 1. **Deprecated FastAPI on_event** - `app.py:38`
```python
@app.on_event("startup")  # ⚠️ Deprecated in FastAPI 0.104+
```
**Fix**: Use lifespan context manager:
```python
from contextlib import asynccontextmanager

@asynccontextmanager
async def lifespan(app: FastAPI):
    # Startup
    await startup_event()
    yield
    # Shutdown

app = FastAPI(lifespan=lifespan)
```

---

### 2. **Tight Coupling Between RAG and LLM** - `app.py`
The `/chat` endpoint has 100+ lines mixing RAG search logic, follow-up detection, and LLM calls.

**Fix**: Create a `ConversationManager` class that orchestrates these components.

---

### 3. **No Health Checks for Individual Components** - `app.py:109`
```python
@app.get("/health")
async def health_check():
    return {"status": "healthy", "ollama_connected": llm.check_connection()}
```
Missing health checks for STT, TTS, and ChromaDB.

**Fix**: Comprehensive health endpoint:
```python
return {
    "stt": stt.check_model_loaded(),
    "tts": tts.check_pipeline_ready(),
    "llm": llm.check_connection(),
    "rag": rag.check_vectorstore_ready()
}
```

---

## 📦 Dependency Risks

### Pinned Versions Needed
Current `requirements.txt` uses `>=` which can cause breaking changes:

| Package | Current | Recommendation |
|---------|---------|----------------|
| `langchain>=0.1.0` | Pin to `~=0.1.0` | LangChain has frequent breaking changes |
| `chromadb>=0.4.0` | Pin to `~=0.4.24` | API changes between minors |
| `faster-whisper>=0.10.0` | OK | Stable API |
| `kokoro>=0.3.4` | OK | Small package, stable |

---

## ✅ Improvement Opportunities (BMAD Recommendations)

### Priority 1: Security Hardening
1. Add input sanitization for file uploads
2. Implement rate limiting (10 req/min for LLM endpoints)
3. Add request ID tracing for debugging

### Priority 2: Performance Optimization
1. Make Ollama calls async
2. Add query embedding cache
3. Implement WebSocket timeouts
4. Consider streaming TTS for lower perceived latency ✓ (already done!)

### Priority 3: Code Quality
1. Extract duplicate logic into shared modules
2. Replace print() with logging framework
3. Add type hints to all public methods
4. Create unit tests for RAGEngine and LLMEngine

### Priority 4: Observability
1. Add structured logging (JSON format)
2. Implement metrics collection (response times, error rates)
3. Create comprehensive health check endpoint

---

## Next Steps

1. **Immediate** (This week): Fix path traversal vulnerability
2. **Short-term** (2 weeks): Implement rate limiting and async Ollama
3. **Medium-term** (1 month): Refactor architecture, add tests
4. **Long-term**: Add monitoring and observability

---

*Report generated using BMAD methodology. For questions, contact the development team.*
