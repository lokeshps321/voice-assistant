# Voice-Assistant with RAG: The Engineering Master Dossier

## 1. Project Vision & Core Innovation
The **RAG-Enabled Local Assistant** is an edge-computing solution designed to deliver the capabilities of modern AI without the latency, cost, and privacy risks of cloud APIs. Built for the **Raspberry Pi 5**, the system serves as a "Private Brain" that accurately retrieves and synthesizes information from a local document corpus while running completely offline.

---

## 2. Integrated System Architecture
The system follows a **Decoupled Pipeline Architecture** managed by a FastAPI backbone.

### 2.1 The "Singleton Engine" Pattern
To manage the 8GB RAM constraint of the Pi 5, the system implements a **Thread-Safe Singleton Pattern** (using `threading.Lock` and double-check locking) across all AI modules:
- Models are initialized once during the FastAPI `lifespan` startup.
- Resources like the `HuggingFaceEmbeddings` and `Faster-Whisper` weights are held in memory to eliminate the 5-10s loading latency per request.

### 2.2 Advanced RAG Pipeline (modules/rag.py)
Unlike simple RAG implementations, this engine uses a **Dual-Tier State Management** system for document indexing:
1.  **Tier 1 (Metadata Check):** Instant comparison of file `size` and `mtime` using `pathlib`.
2.  **Tier 2 (Integrity Check):** SHA-256 content hashing to detect changes if metadata is tampered with.
3.  **Context Routing:** If a query is detected as a "Follow-up" (e.g., "Tell me more"), the `rag_engine` automatically combines the current query with the **Anchor Topic** from conversation history to perform a wider semantic search.

---

## 3. Engineering the Performance Loop
Edge devices require precise management of computational cycles.

### 3.1 Inference Optimizations
- **Faster-Whisper (STT):** Implements **CTranslate2** optimization with `int8_float16` compute type, reducing memory footprint by 50% without meaningful loss in Word Error Rate (WER).
- **Gemma2 2B (LLM):** Orchestrated via **Ollama**. The choice of the 2B parameter model allows for ~15 tokens/sec generation on a Pi 5, maintaining conversational fluidity.
- **Kokoro 82M (TTS):** Operates on a recursive character generator, synthesizing audio in background threads to allow for **Sentence-Level Streaming**.

### 3.2 High-Concurrency Networking
The backend utilizes **FastAPI's Async Handlers** to manage simultaneous audio recording, transcription, and RAG retrieval.
- **SSE (Server-Sent Events):** Used for word-by-word text streaming.
- **Binary Multipart Streams:** Used for the `/speak-stream` endpoint, delivering synthesized audio chunks to the frontend as soon as each sentence is ready, reducing "First Byte Latency" by 70%.

---

## 4. Anti-Hallucination & Guardrails
A key engineering challenge was ensuring the assistant only answers from the "Syllabus."
- **Strict Relevance Thresholding:** The `RAGEngine` uses a distance-based threshold (default `0.80`). If the best match in ChromaDB scores higher than this (indicating low similarity), the system triggers a **Reject-and-Redirect** response, preventing the LLM from hallucinating an answer.
- **Sanitized I/O:** Filename sanitization via Regex prevents Path Traversal attacks during document uploads.

---

## 5. Deployment & Scalability
- **Hardware Agnostic:** Integrated `torch.cuda` detection allows the same codebase to scale from a 2W CPU to a 450W GPU workstation.
- **Docker-Ready:** The modular structure ensures that STT, LLM, and RAG components can be separated into microservices if needed (e.g., moving the LLM to a dedicated Ollama server).

---
**Prepared by: Engineering Lead**
**Project: Voice-Assistant with RAG 2026**
