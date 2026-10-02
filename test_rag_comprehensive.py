"""Fast regression tests for retrieval evidence and visual-answer contracts."""

import threading
import unittest
from collections import Counter

from langchain_core.documents import Document

from modules.llm import _diagram_is_grounded, parse_display_payload
from modules.rag import RAGEngine


class _Splitter:
    def split_text(self, text):
        return [text] if text else []


class _VectorStore:
    def __init__(self, semantic_results=None):
        self.semantic_results = semantic_results or []
        self.added = []

    def add_documents(self, documents):
        self.added.extend(documents)

    def similarity_search_with_score(self, _query, k):
        return self.semantic_results[:k]


def _engine(vectorstore=None):
    """Build a RAG engine without loading embeddings or Chroma."""
    engine = object.__new__(RAGEngine)
    engine._vectorstore = vectorstore or _VectorStore()
    engine.code_splitter = _Splitter()
    engine.text_splitter = _Splitter()
    engine._lexical_cache_lock = threading.Lock()
    engine._lexical_cache = None
    return engine


class EvidenceRetrievalTests(unittest.TestCase):
    def test_pdf_chunks_keep_their_original_page_numbers(self):
        store = _VectorStore()
        engine = _engine(store)

        result = engine.add_document_pages(
            "notes.pdf",
            [(1, "The client sends a request."), (2, "The server validates it.")],
            {"size": 42, "mtime": 1.0},
            "content-hash",
        )

        self.assertEqual(result["status"], "success")
        self.assertEqual([doc.metadata["page_number"] for doc in store.added], [1, 2])
        self.assertEqual(engine.source_label(store.added[1]), "notes.pdf · p. 2")

    def test_hybrid_search_keeps_semantic_and_exact_word_evidence(self):
        semantic_doc = Document(
            page_content="The forecast is discussed here.",
            metadata={"source": "a.txt", "file_name": "a.txt", "chunk_index": 0},
        )
        lexical_doc = Document(
            page_content="The deployment budget is approved by finance.",
            metadata={"source": "b.txt", "file_name": "b.txt", "chunk_index": 0},
        )
        engine = _engine(_VectorStore([(semantic_doc, 0.22)]))
        lexical_tokens = engine._tokenize(lexical_doc.page_content)
        engine._lexical_cache = {
            "corpus": [(lexical_doc, lexical_tokens)],
            "document_frequency": Counter(set(lexical_tokens)),
            "average_length": len(lexical_tokens),
        }

        results = engine.search("deployment budget", top_k=2)

        self.assertEqual(len(results), 2)
        self.assertEqual(results[0][0].metadata["file_name"], "b.txt")
        self.assertIn("hybrid_score", results[0][0].metadata)


class DiagramContractTests(unittest.TestCase):
    def test_valid_diagram_is_preserved(self):
        payload = parse_display_payload(
            '''{
                "format": "diagram",
                "text": "This is the documented flow.",
                "diagram": {
                    "title": "Request flow",
                    "nodes": [
                        {"id": "client", "label": "Client"},
                        {"id": "server", "label": "Server"}
                    ],
                    "edges": [{"from": "client", "to": "server", "label": "sends request"}]
                }
            }'''
        )
        self.assertEqual(payload["format"], "diagram")
        self.assertEqual(payload["diagram"]["nodes"][0]["id"], "client")

    def test_invalid_diagram_falls_back_to_text(self):
        payload = parse_display_payload(
            '''{
                "format": "diagram",
                "text": "Not renderable.",
                "diagram": {"title": "Broken", "nodes": [], "edges": []}
            }'''
        )
        self.assertEqual(payload["format"], "text")
        self.assertIsNone(payload["diagram"])

    def test_diagram_grounding_requires_document_evidence(self):
        diagram = {
            "title": "Request flow",
            "nodes": [{"id": "client", "label": "Client"}, {"id": "server", "label": "Server"}],
            "edges": [{"from": "client", "to": "server", "label": "sends request"}],
        }
        document_context = (
            "--- Evidence [architecture.pdf · p. 2] (chunk 1/1) ---\n"
            "The client sends a request to the server."
        )
        self.assertTrue(_diagram_is_grounded(diagram, document_context))
        self.assertFalse(_diagram_is_grounded(diagram, "Live web search: client server request"))


if __name__ == "__main__":
    unittest.main()
