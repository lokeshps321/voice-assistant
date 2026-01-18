# Voice Assistant - BMAD Risk Analysis Report

**Project**: Voice Assistant with RAG  
**Analysis Date**: 2026-01-18  
**Methodology**: BMAD Agent Code Review

---

## Executive Summary

After comprehensive analysis of the voice-assistant codebase, I've identified **23 potential issues** across 10 categories. The most critical areas requiring attention are **concurrency problems**, **resource management**, and **security hardening**.

| Category | Critical | High | Medium | Low |
|----------|----------|------|--------|-----|
| Concurrency & Thread Safety | 2 | 1 | - | - |
| Memory & Resource Management | 1 | 2 | 1 | - |
| Security Vulnerabilities | - | 2 | 2 | - |
| Error Handling | - | 2 | 2 | - |
| Performance Bottlenecks | - | 1 | 3 | - |
| Code Quality & Maintainability | - | - | 2 | 2 |
| Configuration Issues | - | 1 | 1 | - |
| API Design | - | - | 1 | 1 |

---

## Critical Issues (Fix Immediately)

### 1. Singleton Pattern Thread Safety
**Location**: [rag.py](file:///home/lokesh/voice-assistant/modules/rag.py#L23-28), [llm.py](file:///home/lokesh/voice-assistant/modules/llm.py#L30-34), [stt.py](file:///home/lokesh/voice-assistant/modules/stt.py#L17-21), [tts.py](file:///home/lokesh/voice-assistant/modules/tts.py#L46-50)

**Problem**: The singleton pattern implementation is not thread-safe. In FastAPI's async context with multiple concurrent requests, there's a race condition where two requests could simultaneously create separate instances.

```python
# Current (Not Thread-Safe)
def __new__(cls):
    if cls._instance is None:  # <-- Race condition here
        cls._instance = super().__new__(cls)
    return cls._instance
```

**Risk**: Could lead to:
- Multiple model instances consuming excess GPU memory
- Inconsistent state between instances
- Random crashes under load

**Recommended Fix**:
```python
import threading
_lock = threading.Lock()

def __new__(cls):
    if cls._instance is None:
        with _lock:
            if cls._instance is None:  # Double-check pattern
                cls._instance = super().__new__(cls)
    return cls._instance
```

---

### 2. Global Upload Status Dictionary - Memory Leak
**Location**: [app.py:610](file:///home/lokesh/voice-assistant/app.py#L610)

**Problem**: The `upload_status` dictionary grows indefinitely and is never cleaned up.

```python
upload_status = {}  # Never cleaned - grows forever
```

**Risk**: Over time, this will consume memory unboundedly. In a long-running production environment, this will eventually cause OOM (Out of Memory) errors.

**Recommended Fix**:
```python
from collections import OrderedDict
import threading

class LRUUploadStatus:
    def __init__(self, maxsize=100):
        self._cache = OrderedDict()
        self._lock = threading.Lock()
        self.maxsize = maxsize
    
    def __setitem__(self, key, value):
        with self._lock:
            if key in self._cache:
                self._cache.move_to_end(key)
            self._cache[key] = value
            while len(self._cache) > self.maxsize:
                self._cache.popitem(last=False)
    
    def __getitem__(self, key):
        return self._cache.get(key)
    
    def __contains__(self, key):
        return key in self._cache

upload_status = LRUUploadStatus(maxsize=100)
```

---

## High Severity Issues

### 3. Conversation History Inconsistency Between Stream and Non-Stream
**Location**: [llm.py:183-189](file:///home/lokesh/voice-assistant/modules/llm.py#L183-189) vs [llm.py:324-326](file:///home/lokesh/voice-assistant/modules/llm.py#L324-326)

**Problem**: `chat()` updates conversation history, but `chat_stream()` has it disabled:
```python
# chat_stream() - LINE 324-326
# Conversation history disabled - each question is independent
# self.conversation_history.append(...)
```

**Risk**: Follow-up questions work with `/chat` but break with `/chat-stream`. Users will experience inconsistent behavior.

---

### 4. MD5 Hash for Content Verification
**Location**: [rag.py:64-70](file:///home/lokesh/voice-assistant/modules/rag.py#L64-70)

**Problem**: Using MD5 for hashing is cryptographically weak. While functional for content deduplication, it's vulnerable to collision attacks.

```python
hasher = hashlib.md5()  # Weak hash
```

**Recommended Fix**: Use SHA-256 for better collision resistance:
```python
hasher = hashlib.sha256()
```

---

### 5. Bare Except Clause
**Location**: [rag.py:130-131](file:///home/lokesh/voice-assistant/modules/rag.py#L130-131)

**Problem**: Bare except clause swallows all exceptions silently:
```python
except:
    return False
```

**Risk**: Hides critical errors that could indicate serious problems.

---

### 6. WebSocket Stream Blocking
**Location**: [app.py:516](file:///home/lokesh/voice-assistant/app.py#L516)

**Problem**: The WebSocket endpoint calls `chat_stream()` synchronously in an async context without proper thread handling:
```python
for chunk in llm.chat_stream(message, context=context):  # BLOCKS EVENT LOOP
    await websocket.send_json({"chunk": chunk})
```

**Risk**: Blocks the event loop, preventing other WebSocket connections from being handled.

**Recommended Fix**: Use the same queue-based pattern as `/chat-stream`:
```python
import queue
import threading

chunk_queue = queue.Queue()
def run_sync_generator():
    for chunk in llm.chat_stream(message, context=context):
        chunk_queue.put(("chunk", chunk))
    chunk_queue.put(("done", sources))

thread = threading.Thread(target=run_sync_generator)
thread.start()
```

---

### 7. Hardcoded GPU Device
**Location**: [rag.py:35](file:///home/lokesh/voice-assistant/modules/rag.py#L35)

**Problem**: GPU device is hardcoded to 'cuda':
```python
model_kwargs={'device': 'cuda'},  # Hardcoded - will fail on CPU-only systems
```

**Risk**: Application will crash on systems without CUDA GPUs (like laptops without discrete GPUs).

---

### 8. Undefined Variable in Chat Endpoint
**Location**: [app.py:297-298](file:///home/lokesh/voice-assistant/app.py#L297-298)

**Problem**: `followup_keywords` is referenced but not defined - should be `config.FOLLOWUP_KEYWORDS`:
```python
if not any(kw in content.lower() for kw in followup_keywords):  # UNDEFINED!
```

**Risk**: Will cause `NameError` runtime crashes when processing follow-up questions.

> [!CAUTION]
> This is a **bug** that will crash the application at runtime. This should be fixed immediately.

---

## Medium Severity Issues

### 9. Synchronous PDF Processing
**Location**: [rag.py:238-253](file:///home/lokesh/voice-assistant/modules/rag.py#L238-253)

**Problem**: PDF processing is synchronous and blocks during large file processing.

---

### 10. Missing Input Validation for RAG Queries
**Location**: [rag.py:268-286](file:///home/lokesh/voice-assistant/modules/rag.py#L268-286)

**Problem**: No validation or sanitization of user queries before sending to ChromaDB.

---

### 11. Deprecated FastAPI Event Handler
**Location**: [app.py:49](file:///home/lokesh/voice-assistant/app.py#L49)

**Problem**: Using deprecated `@app.on_event("startup")`:
```python
@app.on_event("startup")  # DEPRECATED in FastAPI 0.95+
```

**Recommended Fix**: Use lifespan context manager.

---

### 12. Magic Numbers in Code
**Location**: Various locations

**Problem**: Many hardcoded values without constants:
- `top_k + 3` (line 309)
- `[:100]` for content hash (line 318)
- 6 messages for conversation history (line 292)
- 1.4 vs 1.15 thresholds (line 334)

---

### 13. Inconsistent Logging
**Location**: Throughout all modules

**Problem**: Mix of `print()` statements and no structured logging. The `config.py` sets up logging but it's not used.

---

### 14. File Path Not Sanitized for Delete
**Location**: [app.py:705-720](file:///home/lokesh/voice-assistant/app.py#L705-720)

**Problem**: `file_name` parameter could potentially be manipulated:
```python
file_path = config.UPLOADS_DIR / file_name  # Could be "../../../etc/passwd"
```

---

### 15. TTS Pipeline Error Not Raised
**Location**: [tts.py:74-76](file:///home/lokesh/voice-assistant/modules/tts.py#L74-76)

**Problem**: Returns empty bytes instead of raising exception, making debugging difficult:
```python
if self._pipeline is None:
    print("TTS pipeline not initialized")
    return b""  # Silent failure
```

---

## Low Severity Issues

### 16. Excessive Comment Duplication
**Location**: [llm.py](file:///home/lokesh/voice-assistant/modules/llm.py)

**Problem**: Very similar prompt templates duplicated in `chat()` and `chat_stream()`.

---

### 17. Unused Variables in API Endpoints
**Location**: [app.py](file:///home/lokesh/voice-assistant/app.py)

Several variables are defined but not used (e.g., `max_context` in chat endpoint).

---

### 18. Missing Docstrings in Helper Functions
**Location**: [app.py:227-247](file:///home/lokesh/voice-assistant/app.py#L227-247)

`_expand_query` could use better documentation.

---

### 19. Hardcoded API Rate Limits
**Location**: [app.py:252, 361](file:///home/lokesh/voice-assistant/app.py#L252)

Rate limits hardcoded as decorators instead of being configurable.

---

## Performance Recommendations

### 20. Embedding Model Loading on Every Request
The embedding model is a singleton but the ChromaDB `similarity_search_with_score` call happens on every search, potentially with cold starts.

### 21. No Connection Pooling for Ollama
Each request creates a new connection to Ollama instead of reusing connections.

### 22. Large Response Token Count
The streaming endpoint doesn't respect the token limit settings from config:
```python
stream = ollama.chat(..., stream=True)  # No num_predict limit
```

### 23. No Caching for Repeated Queries
Identical queries hit the RAG engine every time without any caching layer.

---

## Immediate Action Items

| Priority | Issue | File | Effort |
|----------|-------|------|--------|
| 🔴 P0 | Fix undefined `followup_keywords` variable | app.py:297 | 1 min |
| 🔴 P0 | Add thread-safe singleton pattern | All modules | 15 min |
| 🔴 P0 | Implement LRU cache for upload_status | app.py:610 | 10 min |
| 🟠 P1 | Fix WebSocket blocking issue | app.py:516 | 20 min |
| 🟠 P1 | Move device config to config.py | rag.py:35 | 5 min |
| 🟠 P1 | Enable conversation history in stream | llm.py:324 | 5 min |
| 🟡 P2 | Replace MD5 with SHA-256 | rag.py:66 | 2 min |
| 🟡 P2 | Sanitize file_name in delete endpoint | app.py:706 | 5 min |
| 🟢 P3 | Migrate to lifespan handlers | app.py:49 | 15 min |
| 🟢 P3 | Centralize magic numbers | Various | 30 min |

---

## Summary

The voice-assistant project is **functional but has several production-readiness gaps**. The most critical issues are:

1. **Thread safety** - Current singleton patterns can cause race conditions
2. **Memory management** - Upload status dictionary leaks memory  
3. **Bug** - Undefined variable will cause runtime crashes
4. **Concurrency** - WebSocket endpoint blocks event loop

Addressing the P0 items should take approximately **30 minutes** and will significantly improve stability. The remaining issues can be addressed incrementally.
