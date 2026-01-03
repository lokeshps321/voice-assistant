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

# Set LD_LIBRARY_PATH to include NVIDIA libraries installed in the venv
# This is required for faster-whisper (ctranslate2) to find cuDNN/cuBLAS
VENV_NVIDIA_PATH="$SCRIPT_DIR/venv/lib/python3.10/site-packages/nvidia"
if [ -d "$VENV_NVIDIA_PATH" ]; then
    export LD_LIBRARY_PATH=$(find "$VENV_NVIDIA_PATH" -name "lib" -type d | tr '\n' ':')$LD_LIBRARY_PATH
    echo "[INFO] GPU library paths configured"
fi

echo ""
echo "🎤 Starting Voice Assistant..."
echo "   Open http://localhost:8000 in your browser"
echo ""

# Run the app
python app.py
