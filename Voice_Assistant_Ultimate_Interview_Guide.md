# Voice-Assistant with RAG: The Ultimate Interview & Viva Guide

## PART 1: PROJECT CORE CONCEPT
**What did you build?**
"I developed a privacy-first, offline voice assistant. It doesn't just chat—it performs **Semantic Retrieval** on a local document store (PDF/Code/Text) to answer questions specifically about that data, all while running on low-power hardware like the Raspberry Pi 5."

---

## PART 2: ARCHITECTURE DEEP-DIVE (FOR ENGINEERS)

### 2.1 The "Singleton Engine" Pattern
**Question:** "How do you handle heavy AI models on a device with limited memory?"
**Answer:** "I implemented a **Thread-Safe Singleton Pattern** for the RAG and STT engines. Using `threading.Lock` and double-check locking, I ensure that heavy weights are only loaded into RAM once during the app's `lifespan`. This prevents the system from crashing due to memory fragmentation."

### 2.2 Dual-Tier Document Syncing
**Question:** "How does the assistant know when a file is updated?"
**Answer:** "I built a two-tier change detection system in `rag.py`. First, it checks file metadata (`mtime` and `size`). If those match, it skips the expensive processing. If they don't, it falls back to a **SHA-256 content hash**. This makes re-indexing near-instant for unchanged files."

---

## PART 3: THE RAG PIPELINE (LOGIC DRILL-DOWN)

### 3.1 Content-Aware Chunking
"I don't just split text by character count. In my `RAGEngine`, I use a `RecursiveCharacterTextSplitter` with specific **separators** for code (like `class` or `def`) vs general text. This ensures that a function or a paragraph stays together in a single chunk, preserving its meaning for the AI."

### 3.2 Solving the "Follow-up" Problem
**Question:** "If the user asks 'Tell me more about it', how does the RAG know what 'it' is?"
**Answer:** "I implemented **Context-Aware Query Routing**. My `app.py` detects vague or follow-up queries by checking keywords and word count. If a follow-up is detected, the engine combines the current query with the previous topic question from the conversation history to perform a more accurate search."

---

## PART 4: INTERVIEW Q&A (THE HARD QUESTIONS)

### Q: Why use ChromaDB over a simple JSON search?
**A:** "Because JSON search is literal (keyword matching), but ChromaDB is **Semantic** (vector matching). If the user asks about 'Setup', a vector search will find results for 'Installation' or 'Deployment', which is much more robust."

### Q: How do you handle First-Byte Latency in speech?
**A:** "I implemented **Sentence-Level TTS Streaming**. Instead of waiting for the LLM to finish its entire paragraph, I split the text into sentences and stream them to the `/speak-stream` endpoint. The frontend plays the first sentence while the second is still being synthesized."

### Q: How did you fix the 'Hallucination' problem?
**A:** "By using a **Relevance Threshold** (distance score of ~0.8) and strict **Prompt Engineering**. If the RAG engine doesn't find a high-confidence match in the local docs, it returns an empty context, which triggers the LLM's guardrail to say 'I don't know' instead of making up an answer."

---

## PART 5: SYSTEM FLOW (WHITEBOARD STEPS)
1. **Audio Capture:** Browser WebRTC -> FastAPI `/transcribe`.
2. **STT:** Faster-Whisper (CTranslate2) converts audio to text.
3. **RAG:** chromaDB similarity search -> Extracts top-K chunks.
4. **LLM:** Gemma2 (Ollama) generates response based *only* on those chunks.
5. **TTS:** Kokoro 82M generates WAV audio sentence-by-sentence.
6. **Streaming:** SSE delivers text; WebAudio plays audio chunks.

---

## PART 6: FUTURE SCALABILITY
- **Distributed Workers:** Moving the `/chat` logic to Celery with Redis for multi-user support.
- **NPU Utilization:** Leveraging the Raspberry Pi's potential NPU for even faster STT processing.

---
**Voice-Assistant | Student Master Guide**
**Optimized for: Technical Vivas and Internship Interviews**
