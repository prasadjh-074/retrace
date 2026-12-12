"""Normalized vectors and stable IDs for cosine retrieval."""
import faiss
import numpy as np


def unit(vectors: np.ndarray, dim: int | None = None) -> np.ndarray:
    result = np.asarray(vectors, dtype=np.float32)
    if result.ndim == 1:
        result = result[None, :]
    if result.ndim != 2 or (dim is not None and result.shape[1] != dim):
        raise ValueError("Unexpected embedding shape.")
    norms = np.linalg.norm(result, axis=1, keepdims=True)
    if not np.isfinite(norms).all() or (norms <= 1e-12).any():
        raise ValueError("Every embedding must be finite and nonzero.")
    return np.ascontiguousarray(result / norms)


def flat(dim: int) -> faiss.Index:
    return faiss.IndexIDMap2(faiss.IndexFlatIP(dim))


def add(index: faiss.Index, ids: list[int] | np.ndarray, vectors: np.ndarray) -> None:
    matrix = unit(vectors, index.d)
    row_ids = np.ascontiguousarray(ids, dtype=np.int64)
    if row_ids.ndim != 1 or len(row_ids) != len(matrix) or (row_ids < 0).any():
        raise ValueError("Pass one nonnegative ID per embedding.")
    if len(matrix):
        index.add_with_ids(matrix, row_ids)


def hits(index: faiss.Index, queries: np.ndarray, k: int) -> list[list[tuple[int, float]]]:
    if k < 1:
        raise ValueError("k must be at least 1.")
    matrix = unit(queries, index.d)
    if not index.ntotal:
        return [[] for _ in matrix]
    scores, ids = index.search(matrix, min(k, index.ntotal))
    return [
        [(int(row_id), float(score)) for row_id, score in zip(row_ids, row_scores) if row_id >= 0]
        for row_ids, row_scores in zip(ids, scores)
    ]


def pool(vectors: np.ndarray) -> np.ndarray:
    return unit(unit(vectors).mean(axis=0))[0]
