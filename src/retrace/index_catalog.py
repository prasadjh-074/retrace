"""PostgreSQL-backed, two-tier FAISS readers with serialized mutations."""
from collections import defaultdict
import logging
from pathlib import Path
from threading import RLock
from time import perf_counter
from uuid import UUID

import faiss
import numpy as np
from prometheus_client import Histogram

from .ann import read_index, vector_ids
from .encoders import MODELS
from .vectors import add, flat, hits, unit

VECTOR_SEARCH = Histogram("retrace_vector_search_seconds", "FAISS search time, excluding refresh")
log = logging.getLogger(__name__)


def decode_vector(row) -> np.ndarray:
    return np.frombuffer(row["data"], dtype="<f4")


def compatible(row) -> bool:
    version, dim = MODELS[row["space"]]
    return row["model_version"] == version and row["dim"] == dim


class Space:
    def __init__(self, dim: int):
        self.dim = dim
        self.main = flat(dim)
        self.delta = flat(dim)
        self.owners: dict[int, UUID] = {}
        self.ids: dict[UUID, list[int]] = {}
        self.base_ids: set[int] = set()
        self.tombstones: set[int] = set()
        self.base_revision = 0
        self.snapshot_bytes = 0

    def load(self, index, revision: int, owners: dict[int, UUID], byte_count: int):
        self.main = index
        self.delta = flat(self.dim)
        self.owners = dict(owners)
        self.base_ids = set(owners)
        self.tombstones.clear()
        self.ids = {}
        for vector_id, entity_id in owners.items():
            self.ids.setdefault(entity_id, []).append(vector_id)
        self.base_revision = revision
        self.snapshot_bytes = byte_count

    def put(self, entity_id: UUID, rows):
        if not rows:
            return
        ids = [row["vector_id"] for row in rows]
        delta = [row for row in rows if row["vector_id"] not in self.base_ids]
        if delta:
            add(self.delta, [row["vector_id"] for row in delta], np.array([decode_vector(row) for row in delta]))
        self.owners.update(dict.fromkeys(ids, entity_id))
        self.tombstones.difference_update(ids)
        self.ids[entity_id] = ids

    def drop(self, entity_id: UUID):
        ids = self.ids.pop(entity_id, [])
        delta = [vector_id for vector_id in ids if vector_id not in self.base_ids]
        self.tombstones.update(vector_id for vector_id in ids if vector_id in self.base_ids)
        if delta:
            self.delta.remove_ids(np.asarray(delta, dtype=np.int64))
            for vector_id in delta:
                self.owners.pop(vector_id, None)

    def refine(self, conn, queries, rows):
        ids = sorted({vector_id for row in rows for vector_id, _ in row if vector_id not in self.tombstones})
        originals = {record["vector_id"]: decode_vector(record) for record in conn.execute(
            "SELECT vector_id,data FROM embeddings WHERE vector_id=ANY(%s)", (ids,))}
        return [[(vector_id, float(query @ originals[vector_id])) for vector_id, _ in row if vector_id in originals]
                for query, row in zip(unit(queries, self.dim), rows)]

    def search(self, queries, k: int, conn=None, refine_k: int = 0) -> list[UUID]:
        refine = conn is not None and refine_k > 0 and isinstance(self.main, faiss.IndexIVFPQ)
        limit = max(k * 4, refine_k) if refine else k * 4
        available = max(self.main.ntotal, self.delta.ntotal)
        while True:
            main_hits = hits(self.main, queries, limit)
            if refine:
                main_hits = self.refine(conn, queries, main_hits)
            delta_hits = hits(self.delta, queries, (k * 4 if refine else limit))
            ranks = {}
            enough = True
            for main, delta in zip(main_hits, delta_hits):
                seen = set()
                for vector_id, _ in sorted(main + delta, key=lambda hit: (-hit[1], hit[0])):
                    if vector_id in self.tombstones:
                        continue
                    owner = self.owners.get(vector_id)
                    if owner is not None and owner not in seen:
                        seen.add(owner)
                        ranks[owner] = min(ranks.get(owner, k + 1), len(seen))
                    if len(seen) >= k:
                        break
                enough &= len(seen) >= k
            if enough or limit >= min(available, k * 64):
                return sorted(ranks, key=lambda owner: (ranks[owner], str(owner)))[:k]
            limit *= 2

    def stats(self):
        return {"vectors": self.main.ntotal + self.delta.ntotal - len(self.tombstones), "main": self.main.ntotal,
                "delta": self.delta.ntotal, "tombstones": len(self.tombstones),
                "index_bytes_estimate": (self.snapshot_bytes if self.base_revision else self.main.ntotal * (4 * self.dim + 8))
                + self.delta.ntotal * (4 * self.dim + 8)}


class Catalog:
    def __init__(self, db, threads: int = 2, snapshots: Path | None = None, refine_k: int = 0):
        self.db = db
        self.threads = threads
        self.snapshots = snapshots
        self.refine_k = refine_k
        self.lock = RLock()
        self.spaces = {(kind, space): Space(dim) for kind in ("found", "report")
                       for space, (_, dim) in MODELS.items()}
        self.revision = 0
        self.initialized = False
        self.last_ms = {}
        self.last_snapshot_check = 0.0
        self.snapshot_hint = None

    def restore(self, conn, target: int):
        if self.snapshots is None:
            return
        for (kind, name), space in self.spaces.items():
            rows = conn.execute("""SELECT * FROM index_snapshots WHERE kind=%s AND space=%s AND model_version=%s
                AND revision<=%s ORDER BY revision DESC LIMIT 3""", (kind, name, MODELS[name][0], target)).fetchall()
            for row in rows:
                try:
                    if Path(row["path"]).name != row["path"]:
                        raise ValueError("Invalid snapshot filename.")
                    index = read_index(self.snapshots / row["path"], row["digest"], space.dim)
                    ids = vector_ids(index)
                    if len(ids) != row["vector_count"] or len(ids) != index.ntotal:
                        raise ValueError("Snapshot count is inconsistent.")
                    owners = {}
                    for start in range(0, len(ids), 8192):
                        batch = ids[start:start+8192].tolist()
                        records = conn.execute(
                            """SELECT vector_id,entry_id FROM embeddings
                               WHERE vector_id=ANY(%s) AND space=%s AND model_version=%s""",
                            (batch, name, MODELS[name][0]),
                        )
                        owners.update({rec["vector_id"]: rec["entry_id"] for rec in records})
                    tombstones = set(ids.tolist()) - owners.keys()
                    space.load(index, row["revision"], owners, row["byte_count"])
                    space.tombstones.update(tombstones)
                    break
                except (OSError, RuntimeError, ValueError) as exc:
                    log.warning("Snapshot rejected for %s.%s (%s).", kind, name, type(exc).__name__)
        self.revision = min(space.base_revision for space in self.spaces.values())

    def rebuild(self, conn, target: int):
        self.spaces = {key: Space(space.dim) for key, space in self.spaces.items()}
        with conn.cursor(name="faiss_full_rebuild") as cur:
            cur.execute("""SELECT b.*,e.kind FROM embeddings b JOIN entries e ON e.id=b.entry_id
                           WHERE e.state='open' AND e.expires_at>now()
                           ORDER BY b.entry_id,b.space,b.vector_id""")
            from itertools import groupby

            for (entry_id, kind, name), rows in groupby(cur, lambda row: (row["entry_id"], row["kind"], row["space"])):
                self.spaces[kind, name].put(entry_id, [row for row in rows if compatible(row)])
        self.revision = target

    def refresh(self, conn):
        start = perf_counter()
        target = conn.execute("SELECT revision FROM vector_clock").fetchone()["revision"]
        if self.snapshots is not None and (not self.initialized or start - self.last_snapshot_check > 10):
            self.last_snapshot_check = start
            hint = conn.execute("SELECT max(created_at) AS published FROM index_snapshots").fetchone()["published"]
            if hint != self.snapshot_hint and self.initialized:
                self.spaces = {key: Space(space.dim) for key, space in self.spaces.items()}
                self.initialized = False
            self.snapshot_hint = hint
        if not self.initialized:
            self.restore(conn, target)
            self.initialized = True
        if target < self.revision:
            self.rebuild(conn, target)
        while self.revision < target:
            changes = conn.execute("""SELECT revision,entry_id FROM vector_changes
                WHERE revision>%s AND revision<=%s ORDER BY revision LIMIT 256""",
                (self.revision, target)).fetchall()
            if not changes or changes[-1]["revision"] != self.revision + len(changes):
                self.rebuild(conn, target)
                break
            revisions = {row["entry_id"]: row["revision"] for row in changes}
            ids = list(revisions)
            entries = conn.execute("SELECT id,kind,state,expires_at>now() AS active FROM entries WHERE id=ANY(%s)",
                                   (ids,)).fetchall()
            grouped = defaultdict(list)
            for row in conn.execute("SELECT * FROM embeddings WHERE entry_id=ANY(%s) ORDER BY vector_id", (ids,)):
                if compatible(row):
                    grouped[row["entry_id"], row["space"]].append(row)
            for entry in entries:
                for name in MODELS:
                    space = self.spaces[entry["kind"], name]
                    if revisions[entry["id"]] > space.base_revision:
                        space.drop(entry["id"])
                        if entry["state"] == "open" and entry["active"]:
                            space.put(entry["id"], grouped[entry["id"], name])
            self.revision = changes[-1]["revision"]
        self.last_ms["index_sync"] = (perf_counter() - start) * 1000

    def candidates(self, kind: str, vectors, k: int) -> set[UUID]:
        channels = defaultdict(list)
        for vector in vectors:
            channels[vector.space, vector.channel].append(vector.embedding)
        with self.lock, self.db.connection() as conn:
            conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
            faiss.omp_set_num_threads(self.threads)
            self.refresh(conn)
            result = set()
            start = perf_counter()
            for (space, _), matrix in channels.items():
                result.update(self.spaces[kind, space].search(matrix, k, conn, self.refine_k))
            duration = perf_counter() - start
            self.last_ms["vector_search"] = duration * 1000
            VECTOR_SEARCH.observe(duration)
            return result

    def stats(self):
        with self.lock:
            return {f"{kind}.{space}": index.stats() for (kind, space), index in self.spaces.items()}
