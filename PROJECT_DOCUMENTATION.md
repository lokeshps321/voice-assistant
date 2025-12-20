# Jyothy Voice Assistant

A voice-based Q&A system for classroom use. Students can ask questions about syllabus content using voice or text, and the system responds using document-grounded answers.

## What it does

- Takes voice input (or text) from users
- Searches through indexed documents (PDFs, markdown files)
- Generates answers using a local LLM
- Speaks the response back

## Tech stack

**Speech-to-Text**: faster-whisper (base model)
**Text-to-Speech**: Kokoro (af_heart voice)
**LLM**: Ollama with gemma2:2b
**Vector DB**: ChromaDB with sentence-transformers embeddings
**Backend**: FastAPI
**Frontend**: Vanilla JS

## Project structure

```
voice-assistant/
├── app.py              # Main FastAPI app
├── config.py           # Settings
├── start.sh            # Startup script
├── modules/
│   ├── stt.py         # Whisper transcription
│   ├── tts.py         # Kokoro synthesis
│   ├── llm.py         # Ollama chat
│   └── rag.py         # Document search
├── static/            # CSS, JS
├── templates/         # HTML
└── data/              # Documents to index
```

## How the RAG works

1. Documents in `data/` folder get chunked and embedded on startup
2. User query gets converted to embedding
3. Hybrid search (semantic + BM25 keyword) finds relevant chunks
4. Top chunks are passed to LLM as context
5. LLM generates grounded response

The system refuses to answer questions not covered in the documents.

## Running locally

```bash
# Activate venv
source venv/bin/activate

# Start server
bash start.sh
```

Server runs at `http://localhost:8000`

## Config options

Edit `config.py` to change:
- Whisper model size (base/small/medium)
- TTS voice and speed
- Number of search results
- Chunk size for documents

## Hardware requirements

Works on:
- Laptop with GPU (fast)
- Raspberry Pi 5 8GB (slower but functional)

For Pi deployment, keep Whisper at "base" model for reasonable speed.

## Known limitations

- No streaming responses (waiting for full LLM output)
- Follow-up questions sometimes lose context
- TTS doesn't have true conversational pauses (uses text manipulation)
