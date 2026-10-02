#!/bin/bash

# Voice Assistant Setup Script
# Creates the virtual environment and installs Python dependencies.
# No local models are downloaded - STT/LLM run on Groq, TTS/embeddings on
# Google Gemini, and every model ID is resolved live at runtime.

set -e

GREEN='\033[0;32m'
YELLOW='\033[1;33m'
RED='\033[0;31m'
NC='\033[0m'

print_status()  { echo -e "${GREEN}[OK]${NC} $1"; }
print_warning() { echo -e "${YELLOW}[WARN]${NC} $1"; }
print_error()   { echo -e "${RED}[ERROR]${NC} $1"; }

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

echo "Voice Assistant Setup"
echo "====================="
echo ""

# Step 1: API keys
echo "Step 1: Checking API keys..."
if [ ! -f ".env" ]; then
    cp .env.example .env
    print_warning "Created .env from .env.example - add your API keys before starting:"
    echo "    GROQ_API_KEY   - https://console.groq.com/keys   (STT + LLM)"
    echo "    GEMINI_API_KEY - https://aistudio.google.com/apikey (TTS + embeddings)"
else
    print_status ".env found"
fi

# Step 2: Virtual environment
echo ""
echo "Step 2: Setting up Python virtual environment..."
if [ -d "venv" ]; then
    print_status "Virtual environment already exists"
else
    python3 -m venv venv
    print_status "Virtual environment created"
fi

source venv/bin/activate

# Step 3: Dependencies
echo ""
echo "Step 3: Installing Python dependencies..."
pip install --upgrade pip -q
pip install -r requirements.txt -q
print_status "Python dependencies installed"

# Step 4: Verify the providers answer and models resolve
echo ""
echo "Step 4: Verifying cloud providers..."
python3 -c "
import json
import config  # loads .env
from modules.providers import resolved_models
for role, info in resolved_models().items():
    mark = 'OK  ' if info['status'] == 'ok' else 'FAIL'
    print(f\"  [{mark}] {role:<10} {info['provider']:<7} {info.get('model') or info.get('error')}\")
" || print_warning "Provider check failed - verify your API keys in .env"

echo ""
echo "========================================"
echo -e "${GREEN}Setup complete!${NC}"
echo "========================================"
echo ""
echo "To start the Voice Assistant, run:"
echo ""
echo "  ./start.sh"
echo ""
echo "Then open http://localhost:8000 in your browser"
echo ""
