"""Semantic embedding generation, SQLite caching, and similarity computation.

Supports three runtime tiers gracefully:
1. SentenceTransformer neural embeddings (when installed locally)
2. scikit-learn TfidfVectorizer (when installed)
3. Pure-Python sublinear unigram+bigram TF-IDF (zero heavy binary dependencies for serverless)
"""

from app.services.performance import timed
from collections import Counter
import math
import re
from typing import Dict, List, Optional, Tuple

from app.config import settings
from app.models.entities import EvidenceRecord


_ST_MODEL = None
_ST_STATUS = "uninitialized"

_TOKEN_RE = re.compile(r"[a-z0-9]{2,}")
_STOPWORDS = {
    "the", "and", "for", "with", "that", "this", "from", "was", "were", "are", "been",
    "have", "has", "had", "not", "but", "into", "via", "about", "after", "before", "all",
    "any", "can", "may", "will", "just", "than", "then", "also", "its", "their", "your",
}


def _tokenize_ngrams(text: str) -> List[str]:
    words = [w for w in _TOKEN_RE.findall((text or "").lower()) if w not in _STOPWORDS]
    bigrams = [f"{words[i]}_{words[i + 1]}" for i in range(len(words) - 1)]
    return words + bigrams


def _pure_python_tfidf_vectors(texts: List[str]) -> Tuple[List[Dict[str, float]], Dict[str, float]]:
    """Compute normalized sublinear TF-IDF sparse dicts without numpy/sklearn."""
    tokenized = [_tokenize_ngrams(t) for t in texts]
    n_docs = max(1, len(tokenized))
    df: Counter = Counter()
    for toks in tokenized:
        df.update(set(toks))

    idf: Dict[str, float] = {
        term: math.log((1.0 + n_docs) / (1.0 + freq)) + 1.0
        for term, freq in df.items()
    }

    vectors: List[Dict[str, float]] = []
    for toks in tokenized:
        tf = Counter(toks)
        vec: Dict[str, float] = {}
        norm_sq = 0.0
        for term, count in tf.items():
            w = (1.0 + math.log(count)) * idf.get(term, 1.0)
            vec[term] = w
            norm_sq += w * w
        norm = math.sqrt(norm_sq) or 1.0
        vectors.append({k: v / norm for k, v in vec.items()})
    return vectors, idf


@timed("pairwise_cosine_matrix")
def pairwise_cosine_matrix(matrix) -> List[List[float]]:
    """Compute NxN cosine similarity matrix for dense arrays or pure-Python sparse vectors."""
    try:
        from sklearn.metrics.pairwise import cosine_similarity

        sims = cosine_similarity(matrix)
        return [[float(x) for x in row] for row in sims]
    except Exception:
        n = len(matrix)
        out = [[0.0] * n for _ in range(n)]
        for i in range(n):
            out[i][i] = 1.0
            vi = matrix[i]
            for j in range(i + 1, n):
                vj = matrix[j]
                if isinstance(vi, dict) and isinstance(vj, dict):
                    if len(vi) > len(vj):
                        vi_small, vj_big = vj, vi
                    else:
                        vi_small, vj_big = vi, vj
                    dot = sum(val * vj_big.get(k, 0.0) for k, val in vi_small.items())
                else:
                    dot = sum(float(a) * float(b) for a, b in zip(vi, vj))
                out[i][j] = dot
                out[j][i] = dot
        return out


@timed("get_embedding_model")
def get_embedding_model() -> Tuple[Optional[object], str]:
    """Lazily load SentenceTransformer model; prefer local cache first, then fall back cleanly."""
    global _ST_MODEL, _ST_STATUS
    if _ST_STATUS != "uninitialized":
        return _ST_MODEL, _ST_STATUS

    try:
        from sentence_transformers import SentenceTransformer

        try:
            _ST_MODEL = SentenceTransformer(settings.embedding_model, local_files_only=True)
        except Exception:
            _ST_MODEL = SentenceTransformer(settings.embedding_model, local_files_only=False)
        _ST_STATUS = f"sentence-transformers:{settings.embedding_model}"
    except Exception as exc:
        _ST_MODEL = None
        _ST_STATUS = f"tfidf-fallback ({type(exc).__name__}: {str(exc)[:80]})"
    return _ST_MODEL, _ST_STATUS


@timed("encode_texts_batch")
def encode_texts_batch(texts: List[str]):
    """Encode arbitrary text snippets into normalized vectors using the active ML/TF-IDF backend."""
    if not texts:
        return [], "none"

    model, status_label = get_embedding_model()
    if model is not None:
        vectors = model.encode(texts, normalize_embeddings=True, show_progress_bar=False)
        return vectors, status_label

    try:
        import numpy as np
        from sklearn.feature_extraction.text import TfidfVectorizer

        vectorizer = TfidfVectorizer(ngram_range=(1, 2), stop_words="english", sublinear_tf=True)
        matrix = vectorizer.fit_transform(texts).toarray().astype(np.float32)
        return matrix, status_label
    except Exception:
        vectors, _ = _pure_python_tfidf_vectors(texts)
        return vectors, "pure-python-tfidf-fallback"


def compute_cross_cosine_matrix(texts_a: List[str], texts_b: List[str]) -> Tuple[List[List[float]], str]:
    """Compute rectangular len(texts_a) x len(texts_b) cosine similarity matrix."""
    if not texts_a or not texts_b:
        return [[0.0] * len(texts_b) for _ in texts_a], "none"

    model, status_label = get_embedding_model()
    if model is not None:
        from sklearn.metrics.pairwise import cosine_similarity

        va = model.encode(texts_a, normalize_embeddings=True, show_progress_bar=False)
        vb = model.encode(texts_b, normalize_embeddings=True, show_progress_bar=False)
        sims = cosine_similarity(va, vb)
        return [[max(0.0, float(x)) for x in row] for row in sims], status_label

    combined = list(texts_a) + list(texts_b)
    n_a = len(texts_a)
    try:
        from sklearn.feature_extraction.text import TfidfVectorizer
        from sklearn.metrics.pairwise import cosine_similarity

        vectorizer = TfidfVectorizer(ngram_range=(1, 2), stop_words="english", sublinear_tf=True)
        mat = vectorizer.fit_transform(combined)
        sims = cosine_similarity(mat[:n_a], mat[n_a:])
        return [[max(0.0, float(x)) for x in row] for row in sims], status_label
    except Exception:
        vectors, _ = _pure_python_tfidf_vectors(combined)
        va, vb = vectors[:n_a], vectors[n_a:]
        out: List[List[float]] = []
        for row_vec in va:
            row_sims: List[float] = []
            for col_vec in vb:
                dot = sum(val * col_vec.get(k, 0.0) for k, val in row_vec.items())
                row_sims.append(max(0.0, float(dot)))
            out.append(row_sims)
        return out, "pure-python-tfidf-fallback"


@timed("ensure_record_embeddings")
def ensure_record_embeddings(records: List[EvidenceRecord]):
    """Ensure every EvidenceRecord has a cached embedding or compute normalized TF-IDF matrix."""
    if not records:
        return [], "none"

    model, status_label = get_embedding_model()

    if model is not None:
        import numpy as np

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

    texts = [r.content for r in records]
    try:
        import numpy as np
        from sklearn.feature_extraction.text import TfidfVectorizer

        vectorizer = TfidfVectorizer(ngram_range=(1, 2), stop_words="english", sublinear_tf=True)
        matrix = vectorizer.fit_transform(texts).toarray().astype(np.float32)
        for rec, row in zip(records, matrix):
            rec.embedding_json = [float(x) for x in row.tolist()]
            rec.embedding_model = status_label
        return matrix, status_label
    except Exception:
        vectors, _ = _pure_python_tfidf_vectors(texts)
        for rec in records:
            rec.embedding_model = "pure-python-tfidf-fallback"
        return vectors, "pure-python-tfidf-fallback"


def compute_query_similarities(query: str, records: List[EvidenceRecord]) -> Tuple[List[float], str]:
    """Compute cosine similarity between a search query and all investigation records."""
    if not records or not query.strip():
        return [0.0] * len(records), "none"

    model, status_label = get_embedding_model()
    if model is not None:
        from sklearn.metrics.pairwise import cosine_similarity

        matrix, _ = ensure_record_embeddings(records)
        q_vec = model.encode([query], normalize_embeddings=True, show_progress_bar=False)
        sims = cosine_similarity(q_vec, matrix)[0]
        return [max(0.0, float(s)) for s in sims], status_label

    texts = [r.content for r in records]
    try:
        from sklearn.feature_extraction.text import TfidfVectorizer
        from sklearn.metrics.pairwise import cosine_similarity

        vectorizer = TfidfVectorizer(ngram_range=(1, 2), stop_words="english", sublinear_tf=True)
        doc_matrix = vectorizer.fit_transform(texts)
        q_vec = vectorizer.transform([query])
        sims = cosine_similarity(q_vec, doc_matrix)[0]
        return [max(0.0, float(s)) for s in sims], status_label
    except Exception:
        vectors, idf = _pure_python_tfidf_vectors(texts)
        q_tf = Counter(_tokenize_ngrams(query))
        q_vec: Dict[str, float] = {}
        norm_sq = 0.0
        for term, count in q_tf.items():
            if term in idf:
                w = (1.0 + math.log(count)) * idf[term]
                q_vec[term] = w
                norm_sq += w * w
        q_norm = math.sqrt(norm_sq) or 1.0
        q_unit = {k: v / q_norm for k, v in q_vec.items()}
        sims = [max(0.0, sum(val * doc_vec.get(k, 0.0) for k, val in q_unit.items())) for doc_vec in vectors]
        return sims, "pure-python-tfidf-fallback"
