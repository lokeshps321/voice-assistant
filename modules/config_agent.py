"""
Background Config Agent for Voice Assistant.

Automatically extracts key terms from uploaded documents and updates
Whisper's initial_prompt for better transcription accuracy.

Runs in background after document upload - zero impact on query speed.
"""

import json
import re
from pathlib import Path
from collections import Counter
from typing import Set, Dict, Any
import threading

import config

# Cache file path
CACHE_FILE = config.DATA_DIR / "agent_cache.json"

# Lock for thread-safe cache updates
_agent_lock = threading.Lock()


def extract_key_terms(documents: list) -> Set[str]:
    """
    Extract important technical terms from document content.
    
    Focuses on:
    - Capitalized words (proper nouns, acronyms)
    - Hyphenated terms (V-Model, etc.)
    - Frequently occurring terms
    """
    term_counter = Counter()
    
    for doc_content in documents:
        if not doc_content:
            continue
            
        # Split into words
        words = doc_content.split()
        
        for word in words:
            # Clean punctuation
            clean = word.strip('.,;:()[]{}"\'-!?')
            
            if len(clean) < 3:
                continue
                
            # Keep technical terms:
            # 1. Acronyms (all caps, 2+ chars)
            # 2. Capitalized words (proper nouns)
            # 3. Hyphenated terms
            if clean.isupper() and len(clean) >= 2:
                term_counter[clean] += 1
            elif clean[0].isupper() and not clean.isupper():
                term_counter[clean] += 1
            elif '-' in clean:
                term_counter[clean] += 1
    
    # Get top terms (most frequent, up to 100)
    top_terms = set()
    for term, count in term_counter.most_common(100):
        if count >= 2:  # Appears at least twice
            top_terms.add(term)
    
    return top_terms


def load_cache() -> Dict[str, Any]:
    """Load cached config from file."""
    try:
        if CACHE_FILE.exists():
            with open(CACHE_FILE, 'r') as f:
                return json.load(f)
    except Exception as e:
        print(f"[ConfigAgent] Cache load error: {e}")
    return {}


def save_cache(data: Dict[str, Any]):
    """Save config cache to file."""
    try:
        CACHE_FILE.parent.mkdir(parents=True, exist_ok=True)
        with open(CACHE_FILE, 'w') as f:
            json.dump(data, f, indent=2)
        print(f"[ConfigAgent] Cache saved to {CACHE_FILE}")
    except Exception as e:
        print(f"[ConfigAgent] Cache save error: {e}")


def get_whisper_prompt() -> str:
    """
    Get the dynamic Whisper prompt from cache.
    Falls back to default if cache doesn't exist.
    """
    cache = load_cache()
    
    if 'whisper_prompt' in cache:
        return cache['whisper_prompt']
    
    # Default fallback
    return config.WHISPER_INITIAL_PROMPT if hasattr(config, 'WHISPER_INITIAL_PROMPT') else ""


def update_from_documents():
    """
    Main agent function: Extract terms from RAG and update cache.
    
    Called in background after document upload.
    """
    with _agent_lock:
        try:
            from modules.rag import get_rag_engine
            
            print("[ConfigAgent] Analyzing documents...")
            
            # Get all document content from ChromaDB
            rag = get_rag_engine()
            collection = rag._vectorstore._collection
            result = collection.get(include=['documents', 'metadatas'])
            
            documents = result.get('documents', [])
            
            if not documents:
                print("[ConfigAgent] No documents found")
                return
            
            # Extract key terms
            terms = extract_key_terms(documents)
            
            # Also extract from file names
            for metadata in result.get('metadatas', []):
                if metadata:
                    name = metadata.get('file_name', '')
                    for part in name.replace('.pdf', '').replace('_', ' ').replace('-', ' ').split():
                        if len(part) >= 3:
                            terms.add(part)
            
            # Essential software engineering terms (always include)
            essential = {
                "SEPM", "SDLC", "Scrum", "Waterfall", "Agile", "XP", "Kanban",
                "UML", "CMM", "CMMI", "SRS", "SQA", "SCM", "COCOMO",
                "V-Model", "Spiral", "Prototype", "RAD", "DevOps", "CI/CD",
                "Requirements", "Testing", "Deployment", "Maintenance",
                "Aadhar", "Voter", "PAN", "Aadhaar"
            }
            terms.update(essential)
            
            # Filter out noise words
            noise = {"The", "This", "That", "These", "Those", "For", "And", "But", 
                     "Are", "All", "Each", "How", "What", "Why", "When", "Who",
                     "One", "Two", "Three", "Some", "However", "Although", "Because"}
            terms = terms - noise
            
            # Build Whisper prompt - prioritize essential terms first
            base_prompt = "Software Engineering, college, student, teacher, syllabus"
            
            # Add essential terms first, then extracted terms
            essential_in_docs = terms & essential
            other_terms = terms - essential
            
            # Combine: base + essential + top frequent terms (limit to keep prompt reasonable)
            all_terms = list(essential_in_docs) + sorted(list(other_terms))[:60]
            extracted = ", ".join(all_terms)
            whisper_prompt = f"{base_prompt}, {extracted}"
            
            # Update cache
            cache = load_cache()
            cache['whisper_prompt'] = whisper_prompt
            cache['extracted_terms'] = list(terms)
            cache['term_count'] = len(terms)
            save_cache(cache)
            
            print(f"[ConfigAgent] Updated Whisper prompt with {len(terms)} terms")
            
        except Exception as e:
            print(f"[ConfigAgent] Error: {e}")
            import traceback
            traceback.print_exc()


def run_async():
    """Run the agent in a background thread."""
    thread = threading.Thread(target=update_from_documents, daemon=True)
    thread.start()
    return thread
