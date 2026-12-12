"""Index construction and trusted snapshot I/O."""
from dataclasses import asdict, dataclass
from hashlib import file_digest
from math import isqrt
from pathlib import Path
import os

import faiss
import numpy as np

from .vectors import flat

MIN_POINTS_PER_CENTROID = 39


@dataclass(frozen=True)
class IVF:
    nlist: int
    subquantizers: int
    bits: int
    nprobe: int
    training_size: int


def ivf_parameters(dim: int, size: int, *, training_limit: int = 60000, nprobe: int | None = None) -> IVF | None:
    if min(size, training_limit) < MIN_POINTS_PER_CENTROID * 256:
        return None
    nlist = min(1536, max(32, isqrt(size)), training_limit // MIN_POINTS_PER_CENTROID)
    subquantizers = next(m for m in range(min(64, max(1, dim // 4)), 0, -1) if dim % m == 0)
    training_size = min(size, training_limit, max(MIN_POINTS_PER_CENTROID * max(256, nlist), 12000))
    probes = min(nlist, nprobe if nprobe is not None else max(8, nlist // 12))
    return IVF(nlist, subquantizers, 8, probes, training_size)


def index_for(name: str, dim: int, size: int, *, nprobe: int | None = None, ef_search: int = 128):
    if name == "flat":
        return flat(dim), {}
    if name == "hnsw":
        base = faiss.IndexHNSWFlat(dim, 24, faiss.METRIC_INNER_PRODUCT)
        base.hnsw.efConstruction = 80
        base.hnsw.efSearch = ef_search
        return faiss.IndexIDMap2(base), {"m": 24, "ef_construction": 80, "ef_search": ef_search}
    if name == "ivfpq":
        plan = ivf_parameters(dim, size, nprobe=nprobe)
        if plan is None:
            return flat(dim), {"fallback": "fewer than 39 training examples per PQ centroid"}
        index = faiss.IndexIVFPQ(faiss.IndexFlatIP(dim), dim, plan.nlist, plan.subquantizers,
                                 plan.bits, faiss.METRIC_INNER_PRODUCT)
        index.cp.spherical = True
        index.cp.seed = 42
        index.cp.niter = 13
        index.pq.cp.seed = 42
        index.pq.cp.niter = 12
        index.nprobe = plan.nprobe
        index.use_precomputed_table = -1
        return index, asdict(plan)
    raise ValueError("Unknown FAISS index type.")


def digest_file(path: Path) -> str:
    with path.open("rb") as source:
        return file_digest(source, "sha256").hexdigest()


def write_index(index, path: Path) -> str:
    temporary = path.with_suffix(".partial")
    try:
        faiss.write_index(index, str(temporary))
        with temporary.open("rb") as source:
            os.fsync(source.fileno())
        digest = digest_file(temporary)
        os.replace(temporary, path)
        return digest
    finally:
        temporary.unlink(missing_ok=True)


def read_index(path: Path, expected_digest: str, expected_dim: int):
    if digest_file(path) != expected_digest:
        raise ValueError("Snapshot checksum is invalid.")
    index = faiss.read_index(str(path))
    if index.d != expected_dim or index.metric_type != faiss.METRIC_INNER_PRODUCT or not index.is_trained:
        raise ValueError("Snapshot has an incompatible FAISS index.")
    return index


def vector_ids(index) -> np.ndarray:
    if isinstance(index, faiss.IndexIDMap2):
        return faiss.vector_to_array(index.id_map)
    ivf = faiss.extract_index_ivf(index)
    ids = []
    for cell in range(ivf.nlist):
        size = ivf.invlists.list_size(cell)
        if size:
            pointer = ivf.invlists.get_ids(cell)
            try:
                ids.append(faiss.rev_swig_ptr(pointer, size).copy())
            finally:
                ivf.invlists.release_ids(cell, pointer)
    return np.concatenate(ids) if ids else np.empty(0, dtype="int64")
