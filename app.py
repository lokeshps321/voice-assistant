"""FastAPI backend for the Voice Assistant with RAG."""

import os
import io
import zipfile
import tempfile
import shutil
import json
import re
from pathlib import Path
from typing import List, Optional

from fastapi import FastAPI, UploadFile, File, Form, HTTPException, Request, WebSocket
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, StreamingResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from slowapi import Limiter, _rate_limit_exceeded_handler
from slowapi.util import get_remote_address
from slowapi.errors import RateLimitExceeded
from contextlib import asynccontextmanager
import uvicorn
import time
import asyncio

import config
from modules.stt import get_stt_engine
from modules.tts import get_tts_engine
from modules.llm import get_llm_engine
from modules.rag import get_rag_engine

# Rate limiter setup - protects against DoS attacks
limiter = Limiter(key_func=get_remote_address)


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Modern lifespan context manager for startup/shutdown."""
    # STARTUP
    print("[INFO] Starting Voice Assistant...")
    print("[INFO] Loading models...")
    
    try:
        get_stt_engine()
        print("[OK] STT engine ready")
    except Exception as e:
        print("[WARN] STT engine error: {}".format(e))
    
    try:
        get_tts_engine()
        print("[OK] TTS engine ready")
    except Exception as e:
        print("[WARN] TTS engine error: {}".format(e))
    
    try:
        llm = get_llm_engine()
        if llm.check_connection():
            print("[OK] LLM engine ready")
        else:
            print("[WARN] LLM not connected - ensure Ollama is running")
    except Exception as e:
        print("[WARN] LLM engine error: {}".format(e))
    
    try:
        rag = get_rag_engine()
        print("[OK] RAG engine ready")
        
        # AUTO-INDEX: Run in background so server starts instantly
        asyncio.create_task(_auto_index_background(rag))
            
    except Exception as e:
        print("[WARN] RAG engine error: {}".format(e))
    
    print("\n[INFO] Voice Assistant is ready!")
    print("[INFO] Open http://localhost:8000 in your browser\n")
    
    yield  # App runs here
    
    # SHUTDOWN (optional cleanup)
    print("[INFO] Shutting down Voice Assistant...")


# Initialize FastAPI app with lifespan
app = FastAPI(
    title="Voice Assistant with RAG",
    description="A local voice assistant with document Q&A capabilities",
    version="1.0.0",
    lifespan=lifespan
)

# Mount static files and templates
app.mount("/static", StaticFiles(directory=str(config.BASE_DIR / "static")), name="static")
templates = Jinja2Templates(directory=str(config.BASE_DIR / "templates"))

# Attach rate limiter to app
app.state.limiter = limiter
app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)

# CORS configuration - restrict to localhost for security
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:8000", "http://127.0.0.1:8000"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


async def _auto_index_background(rag):
    """Background task to index files without blocking startup."""
    data_files = list(config.DATA_DIR.glob("*"))
    if not data_files:
        print("[INFO] No files in data folder to index")
        return

    print("[INFO] Found {} files in data folder, indexing in background...".format(len(data_files)))
    for file_path in data_files:
        if file_path.is_file() and file_path.suffix.lower() in config.SUPPORTED_EXTENSIONS:
            try:
                result = await asyncio.to_thread(rag.add_file, str(file_path))
                if result.get("status") == "success":
                    print("  [OK] Indexed: {}".format(file_path.name))
                elif result.get("status") == "skipped":
                    # Status is skipped when metadata/hash matches
                    pass
                else:
                    print("  [WARN] Failed: {} - {}".format(file_path.name, result.get('error', 'Unknown')))
            except Exception as e:
                print("  [WARN] Error indexing {}: {}".format(file_path.name, e))
    print("[INFO] Auto-indexing complete")


@app.get("/", response_class=HTMLResponse)
async def home(request: Request):
    """Serve the main page."""
    return templates.TemplateResponse("index.html", {"request": request})


@app.get("/health")
async def health_check():
    """Comprehensive health check for all components."""
    health_status = {
        "status": "healthy",
        "components": {}
    }
    
    # Check LLM (Ollama)
    try:
        llm = get_llm_engine()
        health_status["components"]["llm"] = {
            "status": "ok" if llm.check_connection() else "error",
            "model": config.OLLAMA_MODEL
        }
    except Exception as e:
        health_status["components"]["llm"] = {"status": "error", "error": str(e)}
        health_status["status"] = "degraded"
    
    # Check STT (Whisper)
    try:
        stt = get_stt_engine()
        health_status["components"]["stt"] = {
            "status": "ok" if stt._model is not None else "error",
            "model": config.WHISPER_MODEL
        }
    except Exception as e:
        health_status["components"]["stt"] = {"status": "error", "error": str(e)}
        health_status["status"] = "degraded"
    
    # Check TTS (Kokoro)
    try:
        tts = get_tts_engine()
        health_status["components"]["tts"] = {
            "status": "ok" if tts._pipeline is not None else "error",
            "voice": config.KOKORO_VOICE
        }
    except Exception as e:
        health_status["components"]["tts"] = {"status": "error", "error": str(e)}
        health_status["status"] = "degraded"
    
    # Check RAG (ChromaDB)
    try:
        rag = get_rag_engine()
        doc_count = len(rag.list_documents())
        health_status["components"]["rag"] = {
            "status": "ok",
            "documents_indexed": doc_count
        }
    except Exception as e:
        health_status["components"]["rag"] = {"status": "error", "error": str(e)}
        health_status["status"] = "degraded"
    
    return health_status


@app.post("/transcribe")
@limiter.limit("30/minute")
async def transcribe_audio(request: Request, audio: UploadFile = File(...)):
    """
    Transcribe audio to text.
    
    Accepts various audio formats (WebM, WAV, etc.) and returns transcription.
    """
    try:
        import tempfile
        import os
        
        # Read audio file
        audio_bytes = await audio.read()
        
        if len(audio_bytes) == 0:
            return {"text": ""}
        
        # Save to temporary file - faster-whisper can handle various formats
        with tempfile.NamedTemporaryFile(delete=False, suffix=".webm") as temp_file:
            temp_file.write(audio_bytes)
            temp_path = temp_file.name
        
        try:
            # Use faster-whisper's file transcription (handles format conversion)
            stt_start = time.perf_counter()
            stt = get_stt_engine()
            text = stt.transcribe_file(temp_path)
            stt_duration = time.perf_counter() - stt_start
            print(f"[TIME] STT: {stt_duration:.2f}s")
            
            if not text or not text.strip():
                print("Warning: Empty transcription result")
            
            return {"text": text}
            
        finally:
            # Clean up temporary file
            if os.path.exists(temp_path):
                try:
                    os.unlink(temp_path)
                except OSError:
                    pass  # File may already be deleted
        
    except Exception as e:
        import traceback
        error_msg = f"Transcription failed: {str(e)}"
        print(f"Transcription error: {error_msg}")
        print(traceback.format_exc())
        return {"text": "", "error": error_msg}


def _expand_query(query: str) -> str:
    """
    Fast static query expansion - no LLM call, instant.
    """
    # Static keyword expansions (instant, no API call)
    expansions = {
        'deploy': 'deployment hosting production Render Streamlit',
        'deployed': 'deployment hosting production Render Streamlit',
        'codebert': 'CodeBERT model GPT comparison selection',
        'gpt': 'GPT CodeBERT model comparison selection',
        'architecture': 'design structure components layers',
        'example': 'e.g. for instance scenario case real-world application use-case',
        'examples': 'e.g. for instance scenario case real-world application use-case',
    }
    
    query_lower = query.lower()
    for keyword, expansion in expansions.items():
        if keyword in query_lower:
            return f"{query} {expansion}"
    
    return query  # No expansion needed



@app.post("/chat")
@limiter.limit("20/minute")  # Rate limit: 20 requests per minute per IP
async def chat(request: Request, message: str = Form(...), use_rag: bool = Form(True)):
    """
    Send a message to the assistant.
    
    If use_rag is True, will search indexed documents for context.
    """
    try:
        llm = get_llm_engine()
        
        # ANTI-HALLUCINATION: Check for obviously off-topic queries FIRST
        message_lower = message.lower()
        if any(keyword in message_lower for keyword in config.OFF_TOPIC_KEYWORDS):
            print(f"[DEBUG] Off-topic query rejected: {message}")
            return {
                "response": "Sorry, that information is not in the uploaded documents. Please ask something related to the syllabus!",
                "sources": []
            }
        
        # Standard settings for all queries
        top_k = config.TOP_K_RESULTS
        max_context = config.MAX_CONTEXT_LENGTH
        
        # Get RAG context if enabled
        context = None
        sources = []
        if use_rag:
            rag = get_rag_engine()
            
            # Query expansion: Add related terms to improve search
            search_query = _expand_query(message)
            
            # Detect if this is a follow-up/detail request
            is_followup = any(kw in message.lower() for kw in config.FOLLOWUP_KEYWORDS)
            
            # Also consider short vague queries as follow-ups (less than 6 words)
            is_vague = len(message.split()) < 6 and not any(
                keyword in message.lower() for keyword in ['what is', 'define', 'how does', 'who is', 'where is']
            )
            
            # Build search query with conversation context
            # BUT: If the message contains a specific topic (3+ word nouns), use it directly
            has_specific_topic = len(message.split()) >= 5 or any(
                word.lower() in message.lower() for word in ['bugflow', 'bug flow', 'waterfall', 'spiral', 'v-model', 'severity', 'accuracy']
            )
            
            # TOPIC SWITCH DETECTION: If message gets a good score on its own, it's a NEW topic
            # This prevents "Pyramid of Giza" from being combined with "waterfall model" context
            if is_vague and not is_followup:
                test_results = rag.search(message, top_k=1)
                if test_results and test_results[0][1] < 0.75:  # Good score = new topic
                    print(f"[DEBUG] Topic switch detected: '{message}' scores {test_results[0][1]:.3f} on its own")
                    is_vague = False  # Treat as new query, not follow-up
                    has_specific_topic = True
            
            if (is_followup or is_vague) and llm.conversation_history and not has_specific_topic:
                # Get the original topic question and assistant context
                # Key fix: Find the LAST non-follow-up user question as the topic anchor
                topic_question = None
                assistant_context = None
                
                # Walk backwards through history to find topic
                for msg in reversed(llm.conversation_history[-6:]):
                    role = msg.get("role", "")
                    content = msg.get("content", "")
                    if role == "assistant" and content and assistant_context is None:
                        # Get more context from assistant (200 chars to capture topic)
                        assistant_context = content[:200]
                    elif role == "user" and content and topic_question is None:
                        # Find the original topic question (not a follow-up)
                        if not any(kw in content.lower() for kw in config.FOLLOWUP_KEYWORDS):
                            topic_question = content
                            break
                
                if topic_question:
                    # Prioritize: original question + current follow-up
                    search_query = f"{topic_question} {message}"
                    print(f"[DEBUG] Follow-up detected. Topic: '{topic_question}' + '{message}'")
                    top_k = min(top_k + 3, 10)
                elif assistant_context:
                    # Fallback: use assistant context if no topic question found
                    search_query = f"{assistant_context} {message}"
                    print(f"[DEBUG] Follow-up with assistant context: {search_query[:80]}...")
                    top_k = min(top_k + 3, 10)
                else:
                    search_query = _expand_query(message)
            else:
                # Use the message directly when it has a specific topic
                search_query = _expand_query(message)
                if has_specific_topic:
                    print(f"[DEBUG] Specific topic detected, using direct query: {message}")
            
            # Perform search
            rag_start = time.perf_counter()
            results = rag.search(search_query, top_k=top_k)
            rag_duration = time.perf_counter() - rag_start
            print(f"[TIME] RAG Search: {rag_duration:.2f}s")
            
            # If no results and it's a follow-up, try searching with just the message
            if not results and (is_followup or is_vague):
                print(f"[DEBUG] No results with context, trying direct query: {message}")
                results = rag.search(message, top_k=top_k)
                search_query = message
            
            if results:
                # Use moderate threshold for follow-ups (1.1), balanced for new questions (0.85)
                # Lower = stricter, higher = more lenient
                context_start = time.perf_counter()
                threshold = 1.1 if (is_followup or is_vague) else 0.85
                # For follow-ups, use higher min_confidence (1.2) since we're searching combined query
                min_conf = 1.2 if (is_followup or is_vague) else 0.80
                context = rag.get_context(search_query, top_k=top_k, relevance_threshold=threshold, min_confidence=min_conf)
                context_duration = time.perf_counter() - context_start
                print(f"[TIME] RAG Context Prep: {context_duration:.2f}s")
                sources = list(set([
                    doc.metadata.get('file_name', 'Unknown')
                    for doc, _ in results
                ]))
                print(f"[DEBUG] Found {len(results)} results from {len(sources)} sources (threshold: {threshold})")
            else:
                print(f"[DEBUG] No results found for query: {search_query}")
        
        # Get response from LLM (async to not block event loop)
        llm_start = time.perf_counter()
        response = await llm.chat_async(message, context=context)
        llm_duration = time.perf_counter() - llm_start
        print(f"[TIME] LLM Chat: {llm_duration:.2f}s")
        return {
            "response": response,
            "sources": sources
        }
        
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/chat-stream")
@limiter.limit("20/minute")  # Rate limit: 20 requests per minute per IP
async def chat_stream(request: Request, message: str = Form(...), use_rag: bool = Form(True)):
    """
    Stream chat response using Server-Sent Events (SSE).
    Returns responses word by word like ChatGPT.
    """
    import json
    
    # ANTI-HALLUCINATION: Check for obviously off-topic queries FIRST
    message_lower = message.lower()
    if any(keyword in message_lower for keyword in config.OFF_TOPIC_KEYWORDS):
        print(f"[DEBUG] Off-topic query rejected (stream): {message}")
        async def reject_generator():
            yield f"data: {json.dumps({'chunk': 'Sorry, that information is not in the uploaded documents. Please ask something related to the syllabus!'})}\\n\\n"
            yield f"data: {json.dumps({'done': True, 'sources': []})}\\n\\n"
        return StreamingResponse(reject_generator(), media_type="text/event-stream")
    
    llm = get_llm_engine()
    
    # Get RAG context if enabled
    context = None
    sources = []
    if use_rag:
        rag = get_rag_engine()
        
        # Detect follow-up questions (using centralized config)
        is_followup = any(kw in message.lower() for kw in config.FOLLOWUP_KEYWORDS)
        is_vague = len(message.split()) < 6 and not any(
            keyword in message.lower() for keyword in ['what is', 'define', 'how does', 'who is', 'where is']
        )
        
        # Build search query with conversation context
        # Key fix: Find the original topic question for follow-ups
        has_specific_topic = len(message.split()) >= 5 or any(
            word.lower() in message.lower() for word in ['bugflow', 'bug flow', 'waterfall', 'spiral', 'v-model', 'severity', 'accuracy']
        )
        
        # TOPIC SWITCH DETECTION: If message gets a good score on its own, it's a NEW topic
        # This prevents "Pyramid of Giza" from being combined with "waterfall model" context
        if is_vague and not is_followup:
            test_results = rag.search(message, top_k=1)
            if test_results and test_results[0][1] < 0.75:  # Good score = new topic
                print(f"[DEBUG] Topic switch detected: '{message}' scores {test_results[0][1]:.3f} on its own")
                is_vague = False  # Treat as new query, not follow-up
                has_specific_topic = True
        
        if (is_followup or is_vague) and llm.conversation_history and not has_specific_topic:
            topic_question = None
            assistant_context = None
            
            for msg in reversed(llm.conversation_history[-6:]):
                role = msg.get("role", "")
                content = msg.get("content", "")
                if role == "assistant" and content and assistant_context is None:
                    assistant_context = content[:200]
                elif role == "user" and content and topic_question is None:
                    if not any(kw in content.lower() for kw in config.FOLLOWUP_KEYWORDS):
                        topic_question = content
                        break
            
            if topic_question:
                search_query = f"{topic_question} {message}"
                top_k = min(config.TOP_K_RESULTS + 3, 10)
            elif assistant_context:
                search_query = f"{assistant_context} {message}"
                top_k = min(config.TOP_K_RESULTS + 3, 10)
            else:
                search_query = _expand_query(message)
                top_k = config.TOP_K_RESULTS
        else:
            search_query = _expand_query(message)
            top_k = config.TOP_K_RESULTS
        
        results = rag.search(search_query, top_k=top_k)
        
        # If no results and it's a follow-up, try direct query
        if not results and (is_followup or is_vague):
            results = rag.search(message, top_k=top_k)
            search_query = message
        
        if results:
            # Use moderate threshold for follow-ups (1.1), balanced for new questions (0.85)
            context_start = time.perf_counter()
            threshold = 1.1 if (is_followup or is_vague) else 0.85
            # For follow-ups, use higher min_confidence (1.2) since we're searching combined query
            min_conf = 1.2 if (is_followup or is_vague) else 0.80
            context = rag.get_context(search_query, top_k=top_k, relevance_threshold=threshold, min_confidence=min_conf)
            context_duration = time.perf_counter() - context_start
            print(f"[TIME] RAG Context Prep: {context_duration:.2f}s")
            sources = list(set([
                doc.metadata.get('file_name', 'Unknown')
                for doc, _ in results
            ]))
    
    import queue
    import threading
    
    # Use a thread-safe queue to stream from sync to async
    chunk_queue = queue.Queue()
    
    def run_sync_generator():
        """Run the sync generator in a thread."""
        try:
            for chunk in llm.chat_stream(message, context=context):
                chunk_queue.put(("chunk", chunk))
            chunk_queue.put(("done", sources))
        except Exception as e:
            chunk_queue.put(("error", str(e)))
    
    # Start the generator in a background thread
    thread = threading.Thread(target=run_sync_generator)
    thread.start()
    
    async def generate():
        """Stream response chunks as SSE events."""
        while True:
            # Non-blocking check with small timeout
            try:
                item = chunk_queue.get(timeout=0.1)
                event_type, data = item
                
                if event_type == "chunk":
                    yield f"data: {json.dumps({'chunk': data})}\n\n"
                elif event_type == "done":
                    yield f"data: {json.dumps({'done': True, 'sources': data})}\n\n"
                    break
                elif event_type == "error":
                    yield f"data: {json.dumps({'error': data})}\n\n"
                    break
            except queue.Empty:
                # Check if thread is still running
                if not thread.is_alive():
                    break
                await asyncio.sleep(0.01)  # Small delay to not block
    
    return StreamingResponse(
        generate(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
        }
    )


@app.websocket("/ws/chat")
async def websocket_chat(websocket: WebSocket):
    """
    WebSocket endpoint for real-time streaming chat.
    Avoids browser buffering issues of SSE.
    """
    await websocket.accept()
    
    try:
        while True:
            # Receive message from client with timeout to prevent memory leaks
            try:
                data = await asyncio.wait_for(
                    websocket.receive_json(), 
                    timeout=config.WEBSOCKET_TIMEOUT_SECONDS
                )
            except asyncio.TimeoutError:
                await websocket.send_json({"error": "Connection timed out"})
                break
            message = data.get('message', '')
            use_rag = data.get('use_rag', True)
            
            llm = get_llm_engine()
            
            # Get RAG context if enabled
            context = None
            sources = []
            if use_rag:
                rag = get_rag_engine()
                search_query = _expand_query(message)
                
                results = rag.search(search_query)
                if results:
                    context = rag.get_context(search_query)
                    sources = list(set([
                        doc.metadata.get('file_name', 'Unknown')
                        for doc, _ in results
                    ]))
            
            # Stream response chunks
            for chunk in llm.chat_stream(message, context=context):
                await websocket.send_json({"chunk": chunk})
            
            # Send completion with sources
            await websocket.send_json({"done": True, "sources": sources})
            
    except Exception as e:
        await websocket.send_json({"error": str(e)})
    finally:
        await websocket.close()

@app.websocket("/ws/transcribe")
async def websocket_transcribe(websocket: WebSocket):
    """Dummy endpoint to stop 403 errors from phantom frontend calls."""
    await websocket.accept()
    try:
        while True:
            await asyncio.wait_for(websocket.receive_text(), timeout=config.WEBSOCKET_TIMEOUT_SECONDS)
    except (asyncio.TimeoutError, Exception):
        pass  # Expected for disconnections and timeouts
    finally:
        await websocket.close()

@app.post("/speak")
@limiter.limit("30/minute")
async def text_to_speech(request: Request, text: str = Form(...), voice: str = Form(None)):
    """
    Convert text to speech.
    
    Returns audio as WAV file.
    """
    try:
        tts_start = time.perf_counter()
        tts = get_tts_engine()
        audio_bytes = tts.synthesize(text, voice=voice)
        tts_duration = time.perf_counter() - tts_start
        print(f"[TIME] TTS: {tts_duration:.2f}s")
        
        if not audio_bytes:
            raise HTTPException(status_code=500, detail="TTS synthesis failed")
        
        return StreamingResponse(
            io.BytesIO(audio_bytes),
            media_type="audio/wav",
            headers={"Content-Disposition": "attachment; filename=response.wav"}
        )
        
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/speak-stream")
@limiter.limit("30/minute")
async def text_to_speech_stream(request: Request, text: str = Form(...), voice: str = Form(None)):
    """
    Stream TTS sentence by sentence for lower perceived latency.
    Returns audio chunks as multipart response.
    """
    import re
    
    def split_into_sentences(text: str) -> list:
        """Split text into sentences for streaming."""
        # Split on sentence endings but keep the punctuation
        sentences = re.split(r'(?<=[.!?])\s+', text.strip())
        return [s.strip() for s in sentences if s.strip()]
    
    async def generate_audio_chunks():
        """Generate and yield audio chunks for each sentence."""
        tts = get_tts_engine()
        sentences = split_into_sentences(text)
        
        for i, sentence in enumerate(sentences):
            if not sentence:
                continue
            
            tts_start = time.perf_counter()
            audio_bytes = await asyncio.to_thread(tts.synthesize, sentence, voice)
            tts_duration = time.perf_counter() - tts_start
            print(f"[STREAM TTS] Sentence {i+1}/{len(sentences)}: {tts_duration:.2f}s")
            
            if audio_bytes:
                # Yield audio with length header for frontend to parse
                length_bytes = len(audio_bytes).to_bytes(4, 'big')
                yield length_bytes + audio_bytes
    
    return StreamingResponse(
        generate_audio_chunks(),
        media_type="application/octet-stream",
        headers={"X-Streaming-TTS": "true"}
    )


# Background upload status tracking with LRU cache to prevent memory leaks
import asyncio
import uuid
from collections import OrderedDict
import threading


class LRUUploadStatus:
    """Thread-safe LRU cache for upload status tracking."""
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
    
    def get(self, key, default=None):
        with self._lock:
            return self._cache.get(key, default)
    
    def __contains__(self, key):
        with self._lock:
            return key in self._cache


upload_status = LRUUploadStatus(maxsize=100)


@app.post("/upload")
@limiter.limit("5/minute")
async def upload_file(request: Request, file: UploadFile = File(...)):
    """
    Upload a file to be indexed.
    For large files (PDFs), processes in background.
    """
    try:
        # Generate upload ID for tracking
        upload_id = str(uuid.uuid4())[:8]
        
        # SECURITY: Sanitize filename to prevent path traversal attacks
        # Remove directory components and dangerous characters
        safe_filename = Path(file.filename).name  # Strip directory components
        safe_filename = re.sub(r'[^\w\s.-]', '_', safe_filename)  # Replace special chars
        if not safe_filename or safe_filename.startswith('.'):
            raise HTTPException(status_code=400, detail="Invalid filename")
        
        file_path = config.UPLOADS_DIR / safe_filename
        content = await file.read()
        
        # Check file size to prevent OOM
        if len(content) > config.MAX_UPLOAD_SIZE:
            raise HTTPException(
                status_code=413, 
                detail=f"File too large. Maximum size is {config.MAX_UPLOAD_SIZE // (1024*1024)}MB."
            )
        
        with open(file_path, 'wb') as f:
            f.write(content)
        
        # For PDFs (large files), process in background
        if file.filename.lower().endswith('.pdf'):
            upload_status[upload_id] = {"status": "processing", "file": file.filename}
            
            # Start background task
            asyncio.create_task(_process_file_background(upload_id, file_path, file.filename))
            
            return {
                "status": "processing",
                "upload_id": upload_id,
                "message": f"Processing {file.filename} in background..."
            }
        
        # For small files, process immediately
        rag = get_rag_engine()
        result = rag.add_file(str(file_path))
        
        return {"results": [result]}
        
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


async def _process_file_background(upload_id: str, file_path: Path, filename: str):
    """Process file in background and update status."""
    try:
        rag = get_rag_engine()
        result = rag.add_file(str(file_path))
        
        upload_status[upload_id] = {
            "status": "done",
            "file": filename,
            "result": result
        }
        
        # Trigger config agent to update Whisper prompt with new terms
        try:
            from modules.config_agent import run_async
            run_async()
        except Exception as e:
            print(f"[WARN] Config agent error: {e}")
            
    except Exception as e:
        upload_status[upload_id] = {
            "status": "error",
            "file": filename,
            "error": str(e)
        }


@app.get("/upload-status/{upload_id}")
async def get_upload_status(upload_id: str):
    """Check status of background upload."""
    status = upload_status.get(upload_id)
    if status is None:
        return {"status": "not_found"}
    return status


@app.get("/files")
async def list_files():
    """List all indexed documents."""
    try:
        rag = get_rag_engine()
        documents = rag.list_documents()
        return {"documents": documents}
        
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.delete("/files/{file_name}")
async def delete_file(file_name: str):
    """Delete a document from the index."""
    try:
        # SECURITY: Sanitize file_name to prevent path traversal
        safe_name = Path(file_name).name
        if not safe_name or safe_name != file_name or '..' in file_name:
            raise HTTPException(status_code=400, detail="Invalid filename")
        
        rag = get_rag_engine()
        result = rag.delete_document(safe_name)
        
        # Also delete from uploads if exists
        file_path = config.UPLOADS_DIR / safe_name
        if file_path.exists():
            file_path.unlink()
        
        return result
        
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/clear")
async def clear_all():
    """Clear all indexed documents and conversation history."""
    try:
        rag = get_rag_engine()
        rag_result = rag.clear_all()
        
        llm = get_llm_engine()
        llm.clear_history()
        
        # Clear uploads folder
        for file in config.UPLOADS_DIR.iterdir():
            if file.is_file():
                file.unlink()
        
        return {"status": "success", "message": "All data cleared"}
        
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/clear-chat")
async def clear_chat_history():
    """Clear only conversation history, keep documents indexed."""
    try:
        llm = get_llm_engine()
        llm.clear_history()
        
        return {"status": "success", "message": "Chat history cleared"}
        
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.get("/voices")
async def get_voices():
    """Get available TTS voices."""
    try:
        tts = get_tts_engine()
        voices = tts.get_available_voices()
        return {"voices": voices, "default": config.KOKORO_VOICE}
        
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


# ==================== ESP32 ENDPOINTS ====================
# These endpoints are optimized for ESP32 microcontroller clients

# Store last audio response for ESP32 to fetch
_esp32_last_audio = None


@app.post("/esp32/voice")
async def esp32_voice_interaction(request: Request):
    """
    ESP32 voice interaction endpoint.
    Receives WAV audio, transcribes, processes, generates TTS response.
    
    Flow: Audio In → STT → LLM + RAG → TTS → Audio Out
    
    Returns JSON with transcription and response text.
    Audio can be fetched from /esp32/audio
    """
    global _esp32_last_audio
    
    try:
        # Read raw audio bytes from request body
        audio_bytes = await request.body()
        
        if len(audio_bytes) == 0:
            return {"error": "No audio received", "transcription": "", "response": ""}
        
        print(f"[ESP32] Received {len(audio_bytes)} bytes of audio")
        
        # Save to temp file for transcription
        with tempfile.NamedTemporaryFile(delete=False, suffix=".wav") as temp_file:
            temp_file.write(audio_bytes)
            temp_path = temp_file.name
        
        try:
            # Step 1: Transcribe audio
            stt = get_stt_engine()
            transcription = stt.transcribe_file(temp_path)
            print(f"[ESP32] Transcription: {transcription}")
            
            if not transcription or not transcription.strip():
                return {"error": "Could not understand audio", "transcription": "", "response": ""}
            
            # Step 2: Get RAG context
            rag = get_rag_engine()
            context = rag.get_context(transcription)
            sources = []
            
            if context:
                results = rag.search(transcription)
                sources = list(set([
                    doc.metadata.get('file_name', 'Unknown')
                    for doc, _ in results
                ]))
            
            # Step 3: Get LLM response
            llm = get_llm_engine()
            response_text = await llm.chat_async(transcription, context=context)
            print(f"[ESP32] Response: {response_text[:100]}...")
            
            # Step 4: Generate TTS audio
            tts = get_tts_engine()
            audio_response = tts.synthesize(response_text)
            
            if audio_response:
                _esp32_last_audio = audio_response
                print(f"[ESP32] Generated {len(audio_response)} bytes of audio")
            
            return {
                "transcription": transcription,
                "response": response_text,
                "sources": sources,
                "audio_available": audio_response is not None
            }
            
        finally:
            if os.path.exists(temp_path):
                os.unlink(temp_path)
                
    except Exception as e:
        print(f"[ESP32] Error: {e}")
        import traceback
        traceback.print_exc()
        raise HTTPException(status_code=500, detail=str(e))


@app.get("/esp32/audio")
async def esp32_get_audio():
    """
    Get the last generated TTS audio for ESP32.
    Returns WAV audio bytes.
    """
    global _esp32_last_audio
    
    if _esp32_last_audio is None:
        raise HTTPException(status_code=404, detail="No audio available")
    
    return StreamingResponse(
        io.BytesIO(_esp32_last_audio),
        media_type="audio/wav",
        headers={"Content-Disposition": "attachment; filename=response.wav"}
    )


@app.post("/esp32/tts")
async def esp32_text_to_speech(text: str = Form(...)):
    """
    Simple TTS endpoint for ESP32.
    Accepts text, returns WAV audio directly.
    """
    try:
        tts = get_tts_engine()
        audio_bytes = tts.synthesize(text)
        
        if not audio_bytes:
            raise HTTPException(status_code=500, detail="TTS synthesis failed")
        
        return StreamingResponse(
            io.BytesIO(audio_bytes),
            media_type="audio/wav",
            headers={"Content-Disposition": "attachment; filename=response.wav"}
        )
        
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


if __name__ == "__main__":
    uvicorn.run(
        "app:app",
        host="0.0.0.0",
        port=8000,
        reload=True
    )
