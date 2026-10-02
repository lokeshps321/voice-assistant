# Voice Assistant with RAG

A general voice and text chatbot. Answers any question, and can also use
your uploaded documents when they are relevant.

## Features

- **Fast** - ~3 second answers (STT 1.4s + LLM 2.9s), no local GPU needed
- **Voice Input/Output** - Speak questions, hear answers
- **Optional documents** - Upload files to ground answers when they match; otherwise it chats normally
- **Small install** - only the embedding model runs locally (CPU-only torch)
- **Zero hardcoded model IDs** - every model is discovered from the provider's
  live API at startup, so upgrades happen without a code change

## Tech Stack

| Component | Provider | Model | How it is chosen |
|-----------|----------|-------|------------------|
| Speech-to-Text | Groq | Whisper Large v3 Turbo | auto: any model emitting `transcription`, `turbo` preferred |
| Language Model | Groq | GPT-OSS 120B | auto: widest context, then largest parameter count |
| Text-to-Speech | Groq (preferred) / Gemini (fallback) | Orpheus / Gemini TTS | auto: Groq if its terms are accepted, else Gemini |
| Embeddings | local (default) | multi-qa-MiniLM-L6 | `EMBED_PROVIDER=local` - free, unlimited, no quota |
| Embeddings (alt) | Google Gemini | gemini-embedding-2 | `EMBED_PROVIDER=gemini` - better quality, 1000/day free cap |
| Vector Database | local | ChromaDB | - |
| Backend | local | FastAPI | - |

Pin any of them with `GROQ_LLM_MODEL`, `GROQ_STT_MODEL`, `GROQ_TTS_MODEL`,
`GEMINI_EMBED_MODEL`, `GEMINI_TTS_MODEL` in `.env`. Leave them empty for
automatic selection. `GET /models` shows what is live and what was chosen.

## Requirements

- Any machine with Python 3.10+ (no GPU required)
- Internet connection
- A Groq API key - https://console.groq.com/keys
- A Google AI Studio key - https://aistudio.google.com/apikey

## Why embeddings run locally

Gemini's free tier allows **1000 embeddings per day**, and indexing a textbook
needs several thousand - a full index would take days. The local MiniLM model
has no quota, no rate limit, and embeds a query in milliseconds, so it is the
default. Set `EMBED_PROVIDER=gemini` in `.env` to use Gemini instead.

The two backends produce incompatible vectors (384 vs 3072 dimensions).
Switching providers means rebuilding `vectorstore/` from scratch - delete the
directory and let the app re-index.

## Enabling fast voice output (recommended)

Gemini's free tier allows only ~10 TTS requests per day. Groq's Orpheus is much
faster with a far more generous free tier, but needs a one-time terms
acceptance:

1. Open https://console.groq.com/playground?model=canopylabs/orpheus-v1-english
2. Accept the model terms
3. Restart the app - it detects this automatically and switches to Groq

No code or config change is needed; the app probes Groq at startup and falls
back to Gemini only when Groq refuses.

## Connect your apps (agent)

Type or say **"connect Google Calendar"** (or Notion, Linear, Jira, Gmail, Drive,
GitHub, or any MCP server address such as `connect https://mcp.example.com/mcp`).
The assistant replies with a **Connect** button: log in, approve, done. Then just
ask: "what's on my calendar tomorrow?", "add a meeting with Ravi at 4pm".

- Reading is instant. Anything that **changes** data (create, send, delete...)
  is shown first and only runs after you say or click **yes**.
- Google needs a one-time OAuth app registration; the chat walks you through it
  and saves the keys locally.
- "disconnect notion" removes a service and forgets its login.
- Needs Node 18+; `./start.sh` starts the agent runtime alongside the app. If the
  runtime is off, chat keeps working as normal document/web Q&A.
- Tests: `python -m unittest tests.test_agent_flow` and `cd agent-runtime && npm test`.

## Quick Start

```bash
# 1. Clone the repository
git clone https://github.com/lokeshps321/voice-assistant.git
cd voice-assistant

# 2. Add your API keys
cp .env.example .env
#    then edit .env and fill in GROQ_API_KEY and GEMINI_API_KEY

# 3. Run setup (creates venv, installs dependencies, verifies providers)
chmod +x setup.sh
./setup.sh

# 4. Start the assistant
./start.sh

# 5. Open browser
# Go to http://localhost:8000
```

## Usage

1. **Ask anything** - Type or hold spacebar / the microphone to speak
2. **Optional documents** - Click `+` to upload PDF/TXT/MD files for document Q&A
3. **Get answers** - Text reply, with optional spoken audio

## Project Structure

```
voice-assistant/
├── app.py              # Main FastAPI server
├── config.py           # Configuration settings
├── modules/
│   ├── providers.py    # Live model discovery + ranking (no hardcoded IDs)
│   ├── stt.py          # Speech-to-Text (Groq Whisper)
│   ├── tts.py          # Text-to-Speech (Groq Orpheus / Gemini)
│   ├── llm.py          # Language Model (Groq)
│   ├── embeddings.py   # Gemini embeddings + quota rate limiting
│   └── rag.py          # Document Retrieval (ChromaDB)
├── templates/          # HTML templates
├── static/             # CSS, JS, fonts
├── data/               # Auto-indexed documents
└── uploads/            # User uploads
```

## Performance (measured)

| Stage | Time |
|-------|------|
| Speech-to-Text (Groq) | ~1.4s |
| RAG retrieval + LLM (local embed + Groq) | ~1.1s |
| Text-to-Speech (Gemini fallback) | ~8s per span, spans run in parallel |
| Text-to-Speech (Groq Orpheus) | much faster - enable it, see above |

## Key Optimizations

- **Dynamic model selection** - best live model per role, no hardcoded IDs
- **Reasoning-aware token budget** - reasoning models are given headroom so
  hidden chain-of-thought cannot consume the visible answer
- **Parallel TTS** - long answers are split into spans and voiced concurrently
  (a paragraph took 116s in one call, seconds when split)
- **Quota-aware embedding** - a sliding-window limiter respects the free-tier
  100/min cap, with quota reserved so live questions never queue behind
  bulk indexing
- **Smallest-file-first indexing** - the assistant answers early instead of
  after the whole corpus lands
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
| `/models` | GET | Live provider catalogue + selected models |
| `/voices` | GET | Available TTS voices for the active provider |
| `/health` | GET | Per-component status with resolved models |

## Documentation

See [PROJECT_DOCUMENTATION.md](PROJECT_DOCUMENTATION.md) for detailed technical documentation.

## License

MIT License
