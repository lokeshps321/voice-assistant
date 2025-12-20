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

# Enable offline mode for HuggingFace libraries
export HF_HUB_OFFLINE=1
export TRANSFORMERS_OFFLINE=1
export HF_DATASETS_OFFLINE=1

# Check if Ollama is running
if ! pgrep -x "ollama" > /dev/null; then
    echo "Starting Ollama service..."
    ollama serve &> /dev/null &
    sleep 2
fi

echo ""
echo "🎤 Starting Voice Assistant..."
echo "   Open http://localhost:8000 in your browser"
echo ""

# Run the app
python app.py
