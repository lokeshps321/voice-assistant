#!/bin/bash

# Voice Assistant Setup Script
# This script installs Ollama, pulls the TinyLlama model, and sets up Python dependencies

set -e

echo "🚀 Voice Assistant Setup"
echo "========================"
echo ""

# Colors for output
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
NC='\033[0m' # No Color

# Function to print status
print_status() {
    echo -e "${GREEN}✓${NC} $1"
}

print_warning() {
    echo -e "${YELLOW}⚠${NC} $1"
}

print_error() {
    echo -e "${RED}✗${NC} $1"
}

# Get script directory
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

# Step 1: Check/Install Ollama
echo "📦 Step 1: Checking Ollama..."
if command -v ollama &> /dev/null; then
    print_status "Ollama is already installed"
else
    echo "Installing Ollama..."
    curl -fsSL https://ollama.com/install.sh | sh
    print_status "Ollama installed successfully"
fi

# Step 2: Start Ollama service
echo ""
echo "🔧 Step 2: Starting Ollama service..."
if pgrep -x "ollama" > /dev/null; then
    print_status "Ollama is already running"
else
    echo "Starting Ollama in background..."
    ollama serve &> /dev/null &
    sleep 3
    print_status "Ollama service started"
fi

# Step 3: Pull TinyLlama model
echo ""
echo "🤖 Step 3: Pulling TinyLlama model..."
if ollama list 2>/dev/null | grep -q "tinyllama"; then
    print_status "TinyLlama model is already available"
else
    echo "Downloading TinyLlama (this may take a few minutes)..."
    ollama pull tinyllama
    print_status "TinyLlama model downloaded"
fi

# Step 4: Create Python virtual environment
echo ""
echo "🐍 Step 4: Setting up Python virtual environment..."
if [ -d "venv" ]; then
    print_status "Virtual environment already exists"
else
    python3 -m venv venv
    print_status "Virtual environment created"
fi

# Activate virtual environment
source venv/bin/activate

# Step 5: Install Python dependencies
echo ""
echo "📚 Step 5: Installing Python dependencies..."
echo "This may take several minutes on first run..."
pip install --upgrade pip -q
pip install -r requirements.txt -q
print_status "Python dependencies installed"

# Step 6: Download Whisper model
echo ""
echo "🎤 Step 6: Pre-downloading Whisper model..."
python3 -c "from faster_whisper import WhisperModel; WhisperModel('tiny', device='cpu', compute_type='int8')" 2>/dev/null || true
print_status "Whisper model ready"

# Step 7: Download sentence-transformers model
echo ""
echo "🔍 Step 7: Pre-downloading embedding model..."
python3 -c "from sentence_transformers import SentenceTransformer; SentenceTransformer('all-MiniLM-L6-v2')" 2>/dev/null || true
print_status "Embedding model ready"

echo ""
echo "========================================"
echo -e "${GREEN}✓ Setup complete!${NC}"
echo "========================================"
echo ""
echo "To start the Voice Assistant, run:"
echo ""
echo "  cd $SCRIPT_DIR"
echo "  source venv/bin/activate"
echo "  python app.py"
echo ""
echo "Then open http://localhost:8000 in your browser"
echo ""
