"""Semantic embedding generation, SQLite caching, and similarity computation."""

from typing import List, Optional, Tuple
import numpy as np
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics.pairwise import cosine_similarity

from app.config import settings
from app.models.entities import EvidenceRecord


_ST_MODEL = None
_ST_STATUS = "uninitialized"


def get_embedding_model() -> Tuple[Optional[object], str]:
    """Lazily load SentenceTransformer model; fall back cleanly to TF-IDF if unavailable."""
    global _ST_MODEL, _ST_STATUS
    if _ST_STATUS != "uninitialized":
        return _ST_MODEL, _ST_STATUS

    try:
        from sentence_transformers import SentenceTransformer

        _ST_MODEL = SentenceTransformer(settings.embedding_model, local_files_only=False)
        _ST_STATUS = f"sentence-transformers:{settings.embedding_model}"
    except Exception as exc:
        _ST_MODEL = None
        _ST_STATUS = f"tfidf-fallback ({type(exc).__name__}: {str(exc)[:80]})"
    return _ST_MODEL, _ST_STATUS


def ensure_record_embeddings(records: List[EvidenceRecord]) -> Tuple[np.ndarray, str]:
    """Ensure every EvidenceRecord has a cached embedding or compute TF-IDF matrix.

    Returns (N x D normalized embedding matrix, backend_label).
    """
    if not records:
        return np.zeros((0, 1), dtype=np.float32), "none"

    model, status_label = get_embedding_model()

    if model is not None:
        missing_indices = [
            idx
            for idx, r in enumerate(records)
            if not r.embedding_json or r.embedding_model != status_label
        ]
        if missing_indices:
            texts_to_encode = [records[idx].content for idx in missing_indices]
            vectors = model.encode(texts_to_encode, normalize_embeddings=True, show_progress_bar=False)
            for idx, vec in zip(missing_indices, vectors):
                records[idx].embedding_json = [float(x) for x in vec.tolist()]
                records[idx].embedding_model = status_label

        matrix = np.array([r.embedding_json for r in records], dtype=np.float32)
        return matrix, status_label

    # Documented TF-IDF fallback if SentenceTransformer model cannot be loaded
    texts = [r.content for r in records]
    vectorizer = TfidfVectorizer(ngram_range=(1, 2), stop_words="english", sublinear_tf=True)
    matrix = vectorizer.fit_transform(texts).toarray().astype(np.float32)
    for rec, row in zip(records, matrix):
        rec.embedding_json = [float(x) for x in row.tolist()]
        rec.embedding_model = status_label
    return matrix, status_label


def compute_query_similarities(query: str, records: List[EvidenceRecord]) -> Tuple[List[float], str]:
    """Compute cosine similarity between a search query and all investigation records."""
    if not records or not query.strip():
        return [0.0] * len(records), "none"

    model, status_label = get_embedding_model()
    if model is not None:
        matrix, _ = ensure_record_embeddings(records)
        q_vec = model.encode([query], normalize_embeddings=True, show_progress_bar=False)
        sims = cosine_similarity(q_vec, matrix)[0]
        return [max(0.0, float(s)) for s in sims], status_label

    texts = [r.content for r in records]
    vectorizer = TfidfVectorizer(ngram_range=(1, 2), stop_words="english", sublinear_tf=True)
    doc_matrix = vectorizer.fit_transform(texts)
    q_vec = vectorizer.transform([query])
    sims = cosine_similarity(q_vec, doc_matrix)[0]
    return [max(0.0, float(s)) for s in sims], status_label
