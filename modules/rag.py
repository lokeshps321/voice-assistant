"""RAG (Retrieval-Augmented Generation) module using ChromaDB and LangChain."""

import os
import threading
from pathlib import Path
from typing import List, Dict, Optional, Tuple
import hashlib

from langchain_text_splitters import RecursiveCharacterTextSplitter
from langchain_huggingface import HuggingFaceEmbeddings
from langchain_chroma import Chroma
from langchain_core.documents import Document

import config

# Thread-safe singleton lock
_rag_lock = threading.Lock()


class RAGEngine:
    """RAG engine for document indexing and retrieval."""
    
    _instance = None
    _embeddings = None
    _vectorstore = None
    
    def __new__(cls):
        """Thread-safe singleton pattern."""
        if cls._instance is None:
            with _rag_lock:
                if cls._instance is None:  # Double-check pattern
                    cls._instance = super().__new__(cls)
        return cls._instance
    
    def __init__(self):
        """Initialize the RAG engine."""
        if RAGEngine._embeddings is None:
            print("Loading embedding model...")
            # Auto-detect GPU with CPU fallback
            try:
                import torch
                device = 'cuda' if torch.cuda.is_available() else 'cpu'
            except ImportError:
                device = 'cpu'
            print(f"  Using device: {device}")
            RAGEngine._embeddings = HuggingFaceEmbeddings(
                model_name=config.EMBEDDING_MODEL,
                model_kwargs={'device': device},
                encode_kwargs={'normalize_embeddings': True}
            )
            print("Embedding model loaded!")
        
        if RAGEngine._vectorstore is None:
            # Initialize or load existing ChromaDB
            RAGEngine._vectorstore = Chroma(
                persist_directory=str(config.VECTORSTORE_DIR),
                embedding_function=self._embeddings,
                collection_name="documents"
            )
            print(f"ChromaDB initialized at {config.VECTORSTORE_DIR}")
        
        # Text splitters for different content types
        self.code_splitter = RecursiveCharacterTextSplitter(
            chunk_size=config.CHUNK_SIZE,
            chunk_overlap=config.CHUNK_OVERLAP,
            separators=["\nclass ", "\ndef ", "\n\n", "\n", " "],
            keep_separator=True
        )
        
        self.text_splitter = RecursiveCharacterTextSplitter(
            chunk_size=config.CHUNK_SIZE,
            chunk_overlap=config.CHUNK_OVERLAP,
            separators=["\n\n", "\n", ". ", " "],
            keep_separator=True
        )
    
    def _get_file_hash(self, file_path: str) -> str:
        """Generate a hash for file content without reading everything into memory."""
        hasher = hashlib.sha256()  # SHA-256 for better collision resistance
        with open(file_path, 'rb') as f:
            for chunk in iter(lambda: f.read(4096), b""):
                hasher.update(chunk)
        return hasher.hexdigest()
    
    def _get_file_metadata(self, file_path: str) -> Dict:
        """Get file size and modification time."""
        path = Path(file_path)
        stats = path.stat()
        return {
            "size": stats.st_size,
            "mtime": stats.st_mtime
        }
    
    def _is_code_file(self, file_path: str) -> bool:
        """Check if a file is a code file based on extension."""
        code_extensions = {'.py', '.js', '.ts', '.jsx', '.tsx', '.java', '.cpp', 
                          '.c', '.h', '.cs', '.go', '.rs', '.rb', '.php', '.swift', 
                          '.kt', '.scala', '.sh', '.bash'}
        return Path(file_path).suffix.lower() in code_extensions

    def file_exists_in_index(self, file_name: str, metadata: Dict) -> str:
        """
        Check if a file with the same name and metadata already exists.
        
        Returns:
            "match": Name and metadata (size/mtime) match
            "hash_needed": Metadata changed, need to check hash
            "new": File name not in index
        """
        try:
            collection = self._vectorstore._collection
            results = collection.get(
                where={"file_name": file_name},
                include=["metadatas"],
                limit=1
            )
            
            if not results or not results["metadatas"]:
                return "new"
                
            m = results["metadatas"][0]
            if (m.get("size") == metadata["size"] and 
                m.get("mtime") == metadata["mtime"]):
                return "match"
            
            return "hash_needed"
        except Exception as e:
            print(f"Index check error for {file_name}: {e}")
            return "new"

    def hash_matches(self, file_name: str, content_hash: str) -> bool:
        """Check if content hash matches existing index."""
        try:
            collection = self._vectorstore._collection
            results = collection.get(
                where={"file_name": file_name},
                include=["metadatas"],
                limit=1
            )
            if results and results["metadatas"]:
                return results["metadatas"][0].get("content_hash") == content_hash
            return False
        except Exception as e:
            print(f"Hash match check error: {e}")
            return False
    
    def add_document(self, file_path: str, content: str, metadata_info: Dict, content_hash: str) -> Dict:
        """
        Add a document to the vector store.
        
        Args:
            file_path: Path to the file
            content: File content
            metadata_info: Tier 1 metadata (size, mtime)
            content_hash: Tier 2 hash
            
        Returns:
            Dict with status and document info
        """
        try:
            file_name = Path(file_path).name
            file_ext = Path(file_path).suffix.lower()
            # Note: content_hash is already passed as a parameter, don't recalculate
            
            # Choose appropriate splitter
            if self._is_code_file(file_path):
                splitter = self.code_splitter
                doc_type = "code"
            else:
                splitter = self.text_splitter
                doc_type = "text"
            
            # Split content into chunks
            chunks = splitter.split_text(content)
            
            # Create documents with metadata
            documents = []
            for i, chunk in enumerate(chunks):
                doc = Document(
                    page_content=chunk,
                    metadata={
                        "source": file_path,
                        "file_name": file_name,
                        "file_type": file_ext,
                        "doc_type": doc_type,
                        "chunk_index": i,
                        "total_chunks": len(chunks),
                        "content_hash": content_hash,
                        "size": metadata_info["size"],
                        "mtime": metadata_info["mtime"]
                    }
                )
                documents.append(doc)
            
            # Add to vector store
            self._vectorstore.add_documents(documents)
            
            return {
                "status": "success",
                "file_name": file_name,
                "chunks": len(chunks),
                "doc_type": doc_type
            }
            
        except Exception as e:
            print(f"Error adding document: {e}")
            return {
                "status": "error",
                "error": str(e)
            }
    
    def add_file(self, file_path: str) -> Dict:
        """
        Add a file to the vector store by reading from disk.
        
        Args:
            file_path: Path to the file
            
        Returns:
            Dict with status and document info
        """
        try:
            path = Path(file_path)
            
            # Check if file exists and is supported
            if not path.exists():
                return {"status": "error", "error": "File not found"}
            
            if path.suffix.lower() not in config.SUPPORTED_EXTENSIONS:
                return {"status": "error", "error": f"Unsupported file type: {path.suffix}"}
            
            # Tier 1: Metadata Check (Instant)
            metadata = self._get_file_metadata(str(path))
            status = self.file_exists_in_index(path.name, metadata)
            
            if status == "match":
                return {"status": "skipped", "file_name": path.name, "reason": "metadata_match"}
            
            # Tier 2: Hash Check (Only if metadata changed)
            content_hash = self._get_file_hash(str(path))
            if status == "hash_needed" and self.hash_matches(path.name, content_hash):
                return {"status": "skipped", "file_name": path.name, "reason": "hash_match"}

            # If we reach here, we need to parse.
            if status != "new":
                print(f"[INFO] {path.name} changed, updating index...")
                self.delete_document(path.name)

            print(f"[INFO] Parsing {path.name}...")
            # Handle PDF files
            if path.suffix.lower() == '.pdf':
                try:
                    from pypdf import PdfReader
                    reader = PdfReader(str(path))
                    num_pages = len(reader.pages)
                    print(f"  [PDF] Extracting {num_pages} pages...")
                    
                    extracted_parts = []
                    for i, page in enumerate(reader.pages):
                        if i % 10 == 0 or i == num_pages - 1:
                            print(f"    - Page {i+1}/{num_pages}")
                        text = page.extract_text()
                        if text:
                            extracted_parts.append(text)
                    content = "\n\n".join(extracted_parts)
                except Exception as e:
                    return {"status": "error", "error": f"Error reading PDF: {e}"}
            else:
                # Read text-based files
                try:
                    with open(path, 'r', encoding='utf-8') as f:
                        content = f.read()
                except UnicodeDecodeError:
                    with open(path, 'r', encoding='latin-1') as f:
                        content = f.read()
            
            return self.add_document(str(path), content, metadata, content_hash)
            
        except Exception as e:
            return {"status": "error", "error": str(e)}
    
    def search(self, query: str, top_k: int = None) -> List[Tuple[Document, float]]:
        """
        Search for relevant documents.
        
        Args:
            query: Search query
            top_k: Number of results to return
            
        Returns:
            List of (document, score) tuples
        """
        top_k = top_k or config.TOP_K_RESULTS
        
        try:
            results = self._vectorstore.similarity_search_with_score(query, k=top_k)
            return results
        except Exception as e:
            print(f"Search error: {e}")
            return []
    
    def get_context(self, query: str, top_k: int = None, relevance_threshold: float = 0.7, min_confidence: float = 0.80) -> str:
        """
        Get formatted context for LLM from relevant documents.
        
        Args:
            query: User query
            top_k: Number of results
            relevance_threshold: Maximum score (distance) to consider relevant.
                                 Lower = stricter, Higher = more lenient.
                                 Default 1.0 for new questions, use 1.3 for follow-ups.
            min_confidence: Minimum confidence for BEST result to be considered valid.
                           If best result score > min_confidence, query is off-topic.
            
        Returns:
            Formatted context string (empty if off-topic or no relevant content)
        """
        results = self.search(query, top_k)
        
        if not results:
            return ""
        
        # CONFIDENCE CHECK: If even the best result is too weak, query is likely off-topic
        best_score = results[0][1]  # First result has lowest distance = best match
        if best_score > min_confidence:
            print(f"[RAG] Query likely off-topic (best score: {best_score:.3f} > {min_confidence})")
            return ""  # Return empty to trigger "not in syllabus" response
        
        context_parts = []
        seen_content = set()  # Avoid duplicate content
        
        for doc, score in results:
            # Filter out low relevance results - use provided threshold
            # Lower score = more relevant (distance-based)
            if score > relevance_threshold:
                continue
                
            content = doc.page_content.strip()
            # Skip if we've seen this content before
            content_hash = hash(content[:100])  # Use first 100 chars as hash
            if content_hash in seen_content:
                continue
            seen_content.add(content_hash)
            
            source = doc.metadata.get('file_name', 'Unknown')
            chunk_info = f"(chunk {doc.metadata.get('chunk_index', 0) + 1}/{doc.metadata.get('total_chunks', 1)})"
            
            context_parts.append(f"--- From {source} {chunk_info} ---\n{content}")
        
        # ANTI-HALLUCINATION: Return empty if no relevant content found
        if not context_parts:
            return ""
        
        return "\n\n".join(context_parts)
    
    def list_documents(self) -> List[Dict]:
        """
        List all indexed documents.
        
        Returns:
            List of document info dicts
        """
        try:
            # Get all documents from the collection
            collection = self._vectorstore._collection
            result = collection.get(include=['metadatas'])
            
            # Group by file
            files = {}
            for metadata in result.get('metadatas', []):
                file_name = metadata.get('file_name', 'Unknown')
                if file_name not in files:
                    files[file_name] = {
                        "file_name": file_name,
                        "source": metadata.get('source', ''),
                        "file_type": metadata.get('file_type', ''),
                        "doc_type": metadata.get('doc_type', ''),
                        "total_chunks": metadata.get('total_chunks', 0),
                        "content_hash": metadata.get('content_hash', '')
                    }
            
            return list(files.values())
            
        except Exception as e:
            print(f"Error listing documents: {e}")
            return []
    
    def delete_document(self, file_name: str) -> Dict:
        """
        Delete a document from the vector store.
        
        Args:
            file_name: Name of the file to delete
            
        Returns:
            Status dict
        """
        try:
            collection = self._vectorstore._collection
            
            # Find and delete documents with this file name
            collection.delete(where={"file_name": file_name})
            
            return {"status": "success", "deleted": file_name}
            
        except Exception as e:
            print(f"Error deleting document: {e}")
            return {"status": "error", "error": str(e)}
    
    def clear_all(self) -> Dict:
        """
        Clear all documents from the vector store.
        
        Returns:
            Status dict
        """
        try:
            # Recreate the collection
            RAGEngine._vectorstore = Chroma(
                persist_directory=str(config.VECTORSTORE_DIR),
                embedding_function=self._embeddings,
                collection_name="documents"
            )
            
            return {"status": "success", "message": "All documents cleared"}
            
        except Exception as e:
            return {"status": "error", "error": str(e)}


# Global instance
rag_engine = None

def get_rag_engine() -> RAGEngine:
    """Get or create the RAG engine singleton."""
    global rag_engine
    if rag_engine is None:
        rag_engine = RAGEngine()
    return rag_engine
