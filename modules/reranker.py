"""Local cross-encoder reranker for RAG second-stage ranking.

Stage 1 (fast): hybrid BM25 + dense retrieves ~50 candidates.
Stage 2 (accurate): this cross-encoder reads (query, chunk) together
and outputs a true relevance score. Keep top 5 for the LLM.

Model: BAAI/bge-reranker-v2-m3 - MIT licensed, CPU-friendly, multilingual.
Lazy-loaded singleton so import never blocks startup or tests.
"""

import logging
import os
import threading
from typing import List, Tuple

from langchain_core.documents import Document

logger = logging.getLogger(__name__)

RERANKER_MODEL = os.getenv("RERANKER_MODEL", "BAAI/bge-reranker-v2-m3")

_lock = threading.Lock()


class Reranker:
    _instance = None
    _model = None
    _failed = False

    def __new__(cls):
        if cls._instance is None:
            with _lock:
                if cls._instance is None:
                    cls._instance = super().__new__(cls)
        return cls._instance

    def _load(self):
        if os.getenv("RERANKER_ENABLED", "0").strip() not in ("1", "true", "yes"):
            return None
        if self._model is not None or self._failed:
            return self._model
        with _lock:
            if self._model is not None or self._failed:
                return self._model
            try:
                from sentence_transformers import CrossEncoder

                logger.info("[reranker] loading %s on cpu", RERANKER_MODEL)
                self._model = CrossEncoder(RERANKER_MODEL, device="cpu")
                logger.info("[reranker] ready")
            except Exception as exc:
                logger.warning("[reranker] unavailable, passing through: %s", exc)
                self._failed = True
        return self._model

    def rerank(
        self, query: str, docs: List[Tuple[Document, float]], top_k: int = 5
    ) -> List[Tuple[Document, float]]:
        """Re-score candidates with cross-encoder, return top_k.

        Falls back to input order when model is unavailable so tests
        and offline startup never break.
        """
        if not docs:
            return []
        model = self._load()
        if model is None:
            return docs[:top_k]
        try:
            pairs = [(query, doc.page_content[:2000]) for doc, _ in docs]
            scores = model.predict(pairs)
            ranked = sorted(zip(docs, scores), key=lambda x: float(x[1]), reverse=True)
            out = []
            for (doc, dist), score in ranked[:top_k]:
                meta = dict(doc.metadata or {})
                meta["rerank_score"] = round(float(score), 4)
                meta["semantic_distance"] = round(float(dist), 4)
                out.append(
                    (
                        Document(page_content=doc.page_content, metadata=meta),
                        float(dist),
                    )
                )
            return out
        except Exception as exc:
            logger.warning("[reranker] scoring failed, passing through: %s", exc)
            return docs[:top_k]


_reranker = None


def get_reranker() -> Reranker:
    global _reranker
    if _reranker is None:
        _reranker = Reranker()
    return _reranker
