"""RAG (Retrieval-Augmented Generation) module using ChromaDB and LangChain."""

import os
import threading
from pathlib import Path
from typing import List, Dict, Optional, Tuple
import hashlib
import math
import re
from collections import Counter

from langchain_text_splitters import RecursiveCharacterTextSplitter
from modules.embeddings import get_embeddings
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
            # Gemini embeddings - no local model, no torch. Uses asymmetric
            # taskType (RETRIEVAL_DOCUMENT when indexing, RETRIEVAL_QUERY when
            # searching), which measurably improves Q&A retrieval.
            RAGEngine._embeddings = get_embeddings()
            print("Embedding provider ready (Gemini)")
        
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
        # A lightweight lexical index complements embeddings. It is built from
        # the persisted Chroma collection, so documents indexed before this
        # feature are included without forcing a re-upload.
        if not hasattr(self, "_lexical_cache"):
            self._lexical_cache = None
            self._lexical_cache_lock = threading.Lock()

    @staticmethod
    def _tokenize(text: str) -> List[str]:
        """Tokenize enough for a compact BM25-style lexical ranker."""
        return re.findall(r"[a-z0-9][a-z0-9_-]{1,}", (text or "").lower())

    @staticmethod
    def _document_key(document: Document) -> Tuple[str, int, int, str]:
        metadata = document.metadata or {}
        return (
            str(metadata.get("source", "")),
            int(metadata.get("page_number", 0) or 0),
            int(metadata.get("chunk_index", 0) or 0),
            document.page_content[:96],
        )

    def _invalidate_lexical_cache(self) -> None:
        with self._lexical_cache_lock:
            self._lexical_cache = None

    def _get_lexical_cache(self) -> Dict:
        """Load a small in-memory lexical corpus from the current collection."""
        with self._lexical_cache_lock:
            if self._lexical_cache is not None:
                return self._lexical_cache

            corpus = []
            try:
                stored = self._vectorstore._collection.get(
                    include=["documents", "metadatas"]
                )
                for text, metadata in zip(
                    stored.get("documents", []), stored.get("metadatas", [])
                ):
                    if not text:
                        continue
                    tokens = self._tokenize(text)
                    if tokens:
                        corpus.append((Document(page_content=text, metadata=metadata or {}), tokens))
            except Exception as exc:
                print(f"Lexical index load error: {exc}")

            document_frequency = Counter()
            for _, tokens in corpus:
                document_frequency.update(set(tokens))
            average_length = (
                sum(len(tokens) for _, tokens in corpus) / len(corpus)
                if corpus else 1.0
            )
            self._lexical_cache = {
                "corpus": corpus,
                "document_frequency": document_frequency,
                "average_length": average_length,
            }
            return self._lexical_cache

    def _lexical_search(self, query: str, top_k: int) -> List[Tuple[Document, float]]:
        """Return BM25-ranked lexical matches across indexed chunks."""
        query_terms = list(dict.fromkeys(self._tokenize(query)))
        cache = self._get_lexical_cache()
        corpus = cache["corpus"]
        if not query_terms or not corpus:
            return []

        document_count = len(corpus)
        average_length = cache["average_length"]
        document_frequency = cache["document_frequency"]
        k1, b = 1.5, 0.75
        ranked = []
        for document, tokens in corpus:
            frequencies = Counter(tokens)
            score = 0.0
            for term in query_terms:
                frequency = frequencies.get(term, 0)
                if not frequency:
                    continue
                df = document_frequency.get(term, 0)
                idf = math.log(1 + (document_count - df + 0.5) / (df + 0.5))
                denominator = frequency + k1 * (1 - b + b * len(tokens) / average_length)
                score += idf * frequency * (k1 + 1) / denominator
            if score > 0:
                ranked.append((document, score))
        ranked.sort(key=lambda item: item[1], reverse=True)
        return ranked[:top_k]
    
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
        return self._add_document_parts(
            file_path,
            [(0, content)],
            metadata_info,
            content_hash,
        )

    def add_document_pages(
        self,
        file_path: str,
        pages: List[Tuple[int, str]],
        metadata_info: Dict,
        content_hash: str,
    ) -> Dict:
        """Index PDF text page-by-page so answer citations stay precise."""
        return self._add_document_parts(file_path, pages, metadata_info, content_hash)

    def _add_document_parts(
        self,
        file_path: str,
        parts: List[Tuple[int, str]],
        metadata_info: Dict,
        content_hash: str,
    ) -> Dict:
        try:
            file_name = Path(file_path).name
            file_ext = Path(file_path).suffix.lower()
            if self._is_code_file(file_path):
                splitter, doc_type = self.code_splitter, "code"
            else:
                splitter, doc_type = self.text_splitter, "text"

            chunk_records = []
            for page_number, text in parts:
                chunks = [
                    chunk for chunk in splitter.split_text(text or "")
                    if chunk and chunk.strip()
                ]
                chunk_records.extend((page_number, chunk) for chunk in chunks)
            if not chunk_records:
                return {"status": "error", "error": "No extractable text found"}

            documents = []
            total_chunks = len(chunk_records)
            for chunk_index, (page_number, chunk) in enumerate(chunk_records):
                documents.append(Document(
                    page_content=chunk,
                    metadata={
                        "source": file_path,
                        "file_name": file_name,
                        "file_type": file_ext,
                        "doc_type": doc_type,
                        "page_number": int(page_number or 0),
                        "chunk_index": chunk_index,
                        "total_chunks": total_chunks,
                        "content_hash": content_hash,
                        "size": metadata_info["size"],
                        "mtime": metadata_info["mtime"],
                    },
                ))

            self._vectorstore.add_documents(documents)
            self._invalidate_lexical_cache()
            return {
                "status": "success",
                "file_name": file_name,
                "chunks": total_chunks,
                "pages": len([part for part in parts if part[1] and part[1].strip()]),
                "doc_type": doc_type,
            }
        except Exception as e:
            print(f"Error adding document: {e}")
            return {"status": "error", "error": str(e)}
    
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
                    
                    extracted_pages = []
                    for i, page in enumerate(reader.pages):
                        if i % 10 == 0 or i == num_pages - 1:
                            print(f"    - Page {i+1}/{num_pages}")
                        # Layout extraction preserves column/heading order when
                        # supported by the installed pypdf version. Fall back to
                        # the normal extractor for older versions.
                        try:
                            text = page.extract_text(extraction_mode="layout")
                        except TypeError:
                            text = page.extract_text()
                        if text:
                            extracted_pages.append((i + 1, text))
                except Exception as e:
                    return {"status": "error", "error": f"Error reading PDF: {e}"}

                if not extracted_pages:
                    return {"status": "error", "error": "No extractable text found"}
                return self.add_document_pages(
                    str(path), extracted_pages, metadata, content_hash
                )
            else:
                # Read text-based files
                try:
                    with open(path, 'r', encoding='utf-8') as f:
                        content = f.read()
                except UnicodeDecodeError:
                    with open(path, 'r', encoding='latin-1') as f:
                        content = f.read()

            if not content or not content.strip():
                return {"status": "error", "error": "No extractable text found"}
            
            return self.add_document(str(path), content, metadata, content_hash)
            
        except Exception as e:
            return {"status": "error", "error": str(e)}
    
    def search(
        self,
        query: str,
        top_k: int = None,
        allowed_files: Optional[List[str]] = None,
        blocked_files: Optional[List[str]] = None,
    ) -> List[Tuple[Document, float]]:
        """
        Search for relevant documents.
        
        Args:
            query: Search query
            top_k: Number of results to return
            allowed_files: Only return chunks from these file names (None = all)
            blocked_files: Never return chunks from these file names
            
        Returns:
            List of (document, score) tuples
        """
        top_k = top_k or config.TOP_K_RESULTS
        allowed = set(allowed_files) if allowed_files is not None else None
        blocked = set(blocked_files or [])

        def visible(document: Document) -> bool:
            name = (document.metadata or {}).get("file_name", "")
            if name in blocked:
                return False
            return allowed is None or name in allowed

        try:
            semantic_results = self._vectorstore.similarity_search_with_score(
                query, k=max(top_k, config.RETRIEVAL_CANDIDATE_K)
            )
            lexical_results = self._lexical_search(
                query, max(top_k, config.RETRIEVAL_LEXICAL_CANDIDATE_K)
            )

            # Reciprocal-rank fusion balances wording matches (lexical) with
            # semantic matches. Keep the distance-like score contract expected
            # by existing relevance gates: lower is better.
            fused = {}
            for rank, (document, distance) in enumerate(semantic_results, start=1):
                key = self._document_key(document)
                fused[key] = {
                    "document": document,
                    "fusion": 1 / (60 + rank),
                    "semantic_distance": float(distance),
                    "lexical_score": 0.0,
                }
            for rank, (document, lexical_score) in enumerate(lexical_results, start=1):
                key = self._document_key(document)
                item = fused.setdefault(key, {
                    "document": document,
                    "fusion": 0.0,
                    "semantic_distance": None,
                    "lexical_score": 0.0,
                })
                # Exact terminology deserves a slight tie-break advantage over
                # a merely similar semantic result. This matters for acronyms,
                # API names, and document-specific vocabulary.
                item["fusion"] += 1.15 / (60 + rank)
                item["lexical_score"] = float(lexical_score)

            ranked = sorted(
                (item for item in fused.values() if visible(item["document"])),
                key=lambda item: item["fusion"],
                reverse=True,
            )
            results = []
            for item in ranked[:top_k]:
                document = item["document"]
                metadata = dict(document.metadata or {})
                metadata["hybrid_score"] = round(item["fusion"], 6)
                metadata["lexical_score"] = round(item["lexical_score"], 4)
                if item["semantic_distance"] is None:
                    # Lexical-only hits remain eligible but never receive a
                    # stronger confidence than a good semantic match.
                    confidence_distance = min(0.79, 1 / (1 + item["lexical_score"]))
                else:
                    confidence_distance = item["semantic_distance"]
                metadata["semantic_distance"] = round(float(confidence_distance), 4)
                results.append((
                    Document(page_content=document.page_content, metadata=metadata),
                    float(confidence_distance),
                ))
            return results
        except Exception as e:
            print(f"Search error: {e}")
            return []

    @staticmethod
    def source_label(document: Document) -> str:
        metadata = document.metadata or {}
        file_name = metadata.get("file_name", "Unknown")
        page_number = int(metadata.get("page_number", 0) or 0)
        return f"{file_name} · p. {page_number}" if page_number else file_name

    def source_labels(self, results: List[Tuple[Document, float]]) -> List[str]:
        """Return stable, page-level labels for answer citations and the UI."""
        labels = []
        for document, _ in results:
            label = self.source_label(document)
            if label not in labels:
                labels.append(label)
        return labels
    
    def select_evidence(
        self,
        results: List[Tuple[Document, float]],
        relevance_threshold: float = 0.7,
        min_confidence: float = 0.80,
    ) -> List[Tuple[Document, float]]:
        """Apply the confidence gates once, then reuse the same evidence everywhere."""
        if not results:
            return []
        best_score = results[0][1]
        if best_score > min_confidence:
            print(
                f"[RAG] Query likely off-topic "
                f"(best score: {best_score:.3f} > {min_confidence})"
            )
            return []

        evidence = []
        seen_content = set()
        for document, score in results:
            if score > relevance_threshold:
                continue
            content_key = hash(document.page_content.strip()[:100])
            if content_key in seen_content:
                continue
            seen_content.add(content_key)
            evidence.append((document, score))
            if len(evidence) >= config.RAG_MAX_EVIDENCE_CHUNKS:
                break
        return evidence

    def format_evidence(self, evidence: List[Tuple[Document, float]]) -> str:
        """Format already-selected chunks for citation-aware answer generation."""
        context_parts = []
        for doc, _ in evidence:
            content = doc.page_content.strip()
            if not content:
                continue
            source = self.source_label(doc)
            chunk_info = (
                f"chunk {doc.metadata.get('chunk_index', 0) + 1}/"
                f"{doc.metadata.get('total_chunks', 1)}"
            )
            context_parts.append(f"--- Evidence [{source}] ({chunk_info}) ---\n{content}")
        return "\n\n".join(context_parts)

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
        return self.format_evidence(
            self.select_evidence(results, relevance_threshold, min_confidence)
        )
    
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
            self._invalidate_lexical_cache()
            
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
            self._invalidate_lexical_cache()
            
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
