# Voice Assistant with RAG

A privacy-first, offline AI voice assistant optimized for Raspberry Pi 5. Answers questions from your uploaded documents using natural voice interaction.

## Features

- **100% Offline** - No internet required after setup
- **Voice Input/Output** - Speak questions, hear answers
- **Document-Based Answers** - Only answers from your uploaded files (no hallucination)
- **Human-Like Voice** - Neural TTS that sounds natural
- **Pi 5 Optimized** - Runs smoothly on 8GB RAM

## Tech Stack

| Component | Technology | Purpose |
|-----------|------------|---------|
| Speech-to-Text | Whisper Small | Voice recognition |
| Language Model | Gemma2:2b (Q4) | AI response generation |
| Text-to-Speech | Kokoro 82M | Natural voice output |
| Vector Database | ChromaDB | Document storage & search |
| Embeddings | MiniLM-L6 | Semantic search |
| Backend | FastAPI | Web server |

## Requirements

- Raspberry Pi 5 (8GB) or any Linux machine
- 32GB+ SD card / storage
- Python 3.10+
- Ollama installed

## Quick Start

```bash
# 1. Clone the repository
git clone https://github.com/lokeshps321/voice-assistant.git
cd voice-assistant

# 2. Run setup (installs dependencies + downloads models)
chmod +x setup.sh
./setup.sh

# 3. Start the assistant
./start.sh

# 4. Open browser
# Go to http://localhost:8000
```

## Usage

1. **Upload Documents** - Click `+` button, select PDF/TXT/MD files
2. **Ask by Voice** - Hold spacebar or microphone button to speak
3. **Get Answers** - AI responds with voice from your documents

## Project Structure

```
voice-assistant/
├── app.py              # Main FastAPI server
├── config.py           # Configuration settings
├── modules/
│   ├── stt.py          # Speech-to-Text (Whisper)
│   ├── tts.py          # Text-to-Speech (Kokoro)
│   ├── llm.py          # Language Model (Ollama)
│   └── rag.py          # Document Retrieval (ChromaDB)
├── templates/          # HTML templates
├── static/             # CSS, JS, fonts
├── data/               # Auto-indexed documents
└── uploads/            # User uploads
```

## Performance

| Device | Response Time |
|--------|---------------|
| Pi 5 (CPU) | 10-15 seconds |
| Desktop (GPU) | 2-3 seconds |

## Key Optimizations

- **Quantized Models** - Gemma2 uses Q4 (4-bit), Whisper uses INT8
- **Singleton Pattern** - Models loaded once, reused
- **Streaming Responses** - Words appear as generated
- **Smart Indexing** - Only re-indexes changed files

## API Endpoints

| Endpoint | Method | Purpose |
|----------|--------|---------|
| `/` | GET | Web interface |
| `/transcribe` | POST | Audio to text |
| `/chat` | POST | Get AI response |
| `/speak` | POST | Text to audio |
| `/upload` | POST | Upload document |
| `/files` | GET | List documents |

## Documentation

See [PROJECT_DOCUMENTATION.md](PROJECT_DOCUMENTATION.md) for detailed technical documentation.

## License

MIT License
