#!/bin/bash

# Quick start script for Voice Assistant
# Assumes setup.sh has already been run

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

# Check if venv exists
if [ ! -d "venv" ]; then
    echo "Virtual environment not found. Please run setup.sh first."
    exit 1
fi

# Activate virtual environment
source venv/bin/activate

# Check API keys are present before wasting time on startup
if [ ! -f ".env" ]; then
    echo "[ERROR] .env not found. Copy .env.example to .env and add your keys."
    exit 1
fi

if ! grep -q "^GROQ_API_KEY=.\+" .env || ! grep -q "^GEMINI_API_KEY=.\+" .env; then
    echo "[ERROR] GROQ_API_KEY and GEMINI_API_KEY must both be set in .env"
    exit 1
fi

echo ""
echo "Starting Voice Assistant..."
echo "   STT + LLM  -> Groq Cloud"
echo "   TTS + Embed -> Google Gemini"
echo "   Models are auto-selected at runtime; see GET /models"
echo ""
echo "   Open http://localhost:8000 in your browser"
echo ""

# Run the app
if [ -d "agent-runtime/node_modules" ]; then
    # Pi agent sidecar (tool loop). Optional: /agent/run falls back
    # to the built-in router when it is not running.
    set -a; source .env; set +a
    (cd agent-runtime && PI_MODEL="${PI_MODEL:-groq/openai/gpt-oss-120b}" \
        BACKEND_URL="${BACKEND_URL:-http://localhost:8000}" \
        nohup node server.mjs > /tmp/pi_sidecar.log 2>&1 &) 
    echo "   Pi agent sidecar -> http://localhost:8001"
fi
python app.py
