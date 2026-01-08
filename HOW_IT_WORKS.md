#  Voice Assistant - How It Works

A complete guide to understand this AI Voice Assistant project for learning purposes.

---

##  Project Overview

This is a **Voice-Enabled RAG (Retrieval-Augmented Generation) Assistant** designed for classroom use. Teachers can use it to help answer student questions based on uploaded syllabus documents.

### What it does:
1. **Listen** - Students speak their question
2. **Understand** - Speech is converted to text
3. **Search** - Finds relevant info from uploaded documents
4. **Answer** - AI generates a helpful response
5. **Speak** - Response is spoken aloud

---

##  Architecture

```
┌─────────────────────────────────────────────────────────────────┐
│                        VOICE ASSISTANT                          │
├─────────────────────────────────────────────────────────────────┤
│                                                                 │
│   ┌─────────┐    ┌─────────┐    ┌─────────┐    ┌─────────┐    │
│   │   STT   │───▶│   RAG   │───▶│   LLM   │───▶│   TTS   │    │
│   │ Whisper │    │ChromaDB │    │ Gemma2  │    │ Kokoro  │    │
│   └─────────┘    └─────────┘    └─────────┘    └─────────┘    │
│       ▲                                              │         │
│       │              FastAPI Backend                 ▼         │
│   [Voice In]                                    [Voice Out]    │
│                                                                 │
└─────────────────────────────────────────────────────────────────┘
```

---

##  Technology Stack

### 1. Speech-to-Text (STT) - Whisper
- **Library**: `faster-whisper`
- **Model**: `tiny` (75MB) - smallest and fastest
- **What it does**: Converts spoken audio to text
- **File**: `modules/stt.py`

```python
# How STT works:
audio_data  to  Whisper Model  to  "What is Python?"
```

### 2. Text-to-Speech (TTS) - Kokoro
- **Library**: `kokoro`
- **Model**: `Kokoro-82M` (82MB)
- **Voice**: `af_heart` - warm, natural English voice
- **What it does**: Converts text response to speech
- **File**: `modules/tts.py`

```python
# How TTS works:
"Python is a programming language..."  to  Kokoro  to  Audio playback
```

### 3. RAG (Retrieval-Augmented Generation)
- **Vector Database**: ChromaDB
- **Embeddings**: `multi-qa-MiniLM-L6-cos-v1` (90MB) - optimized for Q&A
- **Framework**: LangChain
- **What it does**: Finds relevant info from documents
- **File**: `modules/rag.py`

```python
# How RAG works:
Question  to  Find Similar Chunks  to  Get Top 6 Matches  to  Send to LLM
```

**RAG Settings:**
| Setting | Value | Purpose |
|---------|-------|---------|
| Chunk Size | 800 | Characters per chunk |
| Chunk Overlap | 200 | Overlap between chunks |
| Top K Results | 6 | Number of chunks retrieved |
| Max Context | 4000 | Characters sent to LLM |

### 4. LLM (Large Language Model) - Gemma2
- **Provider**: Ollama (local inference)
- **Model**: `gemma2:2b` (1.6GB)
- **What it does**: Generates intelligent answers
- **File**: `modules/llm.py`

```python
# How LLM works:
[Context from RAG] + [Question]  to  Gemma2  to  "Python is a programming language..."
```

---

##  Project Structure

```
voice-assistant/
├── app.py                 # Main FastAPI application
├── config.py              # All configuration settings
├── requirements.txt       # Python dependencies
├── start.sh              # Startup script
│
├── modules/              # Core functionality
│   ├── stt.py            # Speech-to-Text (Whisper)
│   ├── tts.py            # Text-to-Speech (Kokoro)
│   ├── llm.py            # LLM integration (Ollama)
│   └── rag.py            # RAG with ChromaDB
│
├── templates/            # HTML templates
│   └── index.html        # Main web interface
│
├── static/               # Frontend assets
│   ├── css/styles.css    # Styling
│   └── js/app.js         # JavaScript logic
│
├── data/                 # Put your PDFs here!
│   └── *.pdf             # Auto-indexed on startup
│
└── vectorstore/          # ChromaDB storage
    └── (auto-generated)
```

---

##  How the Flow Works

### Step 1: Document Indexing (at startup)
```
data/*.pdf 
    ↓
PDF Text Extraction (PyMuPDF)
    ↓
Text Splitting (800 char chunks)
    ↓
Embedding Generation (MiniLM)
    ↓
Store in ChromaDB
```

### Step 2: Question Processing (when user asks)
```
User speaks: "What is Python?"
    ↓
STT (Whisper): Convert speech  to  text
    ↓
RAG Search: Find 6 most relevant chunks
    ↓
LLM (Gemma2): Generate answer using context
    ↓
TTS (Kokoro): Convert answer  to  speech
    ↓
User hears: "Python is a programming language..."
```

---

##  Configuration (config.py)

```python
# STT Settings
WHISPER_MODEL = "tiny"        # Smallest model
WHISPER_DEVICE = "cpu"        # CPU inference
WHISPER_COMPUTE_TYPE = "int8" # Fast on ARM

# TTS Settings
TTS_MODEL = "kokoro"
TTS_VOICE = "af_heart"        # Warm English voice

# LLM Settings
OLLAMA_MODEL = "gemma2:2b"    # 1.6GB model
OLLAMA_HOST = "http://localhost:11434"

# RAG Settings
EMBEDDING_MODEL = "sentence-transformers/multi-qa-MiniLM-L6-cos-v1"
CHUNK_SIZE = 800
CHUNK_OVERLAP = 200
TOP_K_RESULTS = 6
MAX_CONTEXT_LENGTH = 4000
```

---

##  API Endpoints

| Endpoint | Method | Description |
|----------|--------|-------------|
| `/` | GET | Main web interface |
| `/transcribe` | POST | Speech-to-text |
| `/chat` | POST | Get AI response |
| `/chat/stream` | POST | Streaming response |
| `/synthesize` | POST | Text-to-speech |
| `/upload` | POST | Upload document |
| `/files` | GET | List indexed files |
| `/health` | GET | Server status |

---

##  Raspberry Pi 5 Optimization

This project is optimized for Raspberry Pi 5:

| Component | Optimization |
|-----------|-------------|
| STT | Tiny Whisper + INT8 quantization |
| TTS | Kokoro 82M (small model) |
| LLM | Gemma2:2b (1.6GB) via Ollama |
| Embeddings | MiniLM (90MB) |
| Inference | CPU-only, no GPU needed |

**Expected Performance on Pi 5:**
- Response time: 8-15 seconds
- Memory usage: ~4GB RAM
- Storage: ~3GB for models

---

##  How to Run

```bash
# 1. Navigate to project
cd voice-assistant

# 2. Activate virtual environment
source venv/bin/activate

# 3. Start Ollama (in background)
ollama serve &

# 4. Run the application
python app.py

# 5. Open browser
# http://localhost:8000
```

---

##  Key Concepts Explained

### What is RAG?
**Retrieval-Augmented Generation** combines:
1. **Retrieval**: Find relevant documents
2. **Augmentation**: Add that info to the prompt
3. **Generation**: LLM generates answer using the context

This prevents the AI from making things up!

### What are Embeddings?
Embeddings convert text to numbers (vectors). Similar texts have similar vectors. This allows us to find relevant content by comparing vectors.

### What is ChromaDB?
A vector database that stores and searches embeddings efficiently. It's like a search engine for your documents.

### What is Ollama?
A tool to run LLMs locally on your computer. No internet needed, privacy-friendly!

---

##  Use Case: Classroom Assistant

1. **Teacher uploads** syllabus PDFs to `data/` folder
2. **System indexes** documents automatically at startup
3. **Student asks** a question via voice
4. **AI searches** the syllabus for relevant info
5. **AI answers** using only syllabus content
6. **Response is spoken** aloud

This ensures students get accurate answers from official course materials!

---

##  Summary Table

| Feature | Technology | Size | Purpose |
|---------|------------|------|---------|
| Voice Input | Whisper tiny | 75MB | Speech  to  Text |
| Voice Output | Kokoro | 82MB | Text  to  Speech |
| AI Brain | Gemma2:2b | 1.6GB | Generate answers |
| Document Search | ChromaDB + MiniLM | 90MB | Find relevant info |
| Backend | FastAPI | - | API server |
| Frontend | HTML/JS | - | Web interface |

---

##  Built With

- **Python 3.10+**
- **FastAPI** - Web framework
- **LangChain** - RAG framework
- **ChromaDB** - Vector database
- **Ollama** - Local LLM inference
- **Whisper** - Speech recognition
- **Kokoro** - Text-to-speech

---

*Created for learning purposes. Feel free to explore and modify!* 
