"""Train and publish transaction-versioned snapshots without blocking live readers."""
from pathlib import Path
from uuid import uuid4

import faiss
import numpy as np

from .ann import index_for, write_index
from .encoders import MODELS
from .index_catalog import decode_vector
from .vectors import add, unit

SELECT_VECTORS = """
    SELECT b.vector_id,b.data FROM embeddings b JOIN entries e ON e.id=b.entry_id
    WHERE b.space=%s AND b.model_version=%s AND b.dim=%s
      AND e.kind=%s AND e.state='open' AND e.expires_at>now()
"""


def compact(db, directory: Path, algorithm: str = "ivfpq", threads: int = 2, nprobe: int | None = None):
    directory.mkdir(exist_ok=True, parents=True, mode=0o700)
    snapshots = []
    faiss.omp_set_num_threads(threads)
    with db.connection() as conn:
        conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        revision = conn.execute("SELECT revision FROM vector_clock").fetchone()["revision"]
        for kind in ("found", "report"):
            for space, (version, dim) in MODELS.items():
                args = (space, version, dim, kind)
                count = conn.execute("SELECT count(*) AS n FROM (" + SELECT_VECTORS + ") AS active", args).fetchone()["n"]
                index, params = index_for(algorithm, dim, count, nprobe=nprobe)
                if not index.is_trained:
                    sample = conn.execute(SELECT_VECTORS + " ORDER BY hashint8(b.vector_id) LIMIT %s",
                                          (*args, params["training_size"])).fetchall()
                    index.train(unit(np.array([decode_vector(row) for row in sample]), dim))
                with conn.cursor(name="snapshot_vectors") as cur:
                    cur.execute(SELECT_VECTORS + " ORDER BY b.vector_id", args)
                    while batch := cur.fetchmany(4096):
                        add(index, [row["vector_id"] for row in batch], np.array([decode_vector(row) for row in batch]))
                path = directory / f"{kind}-{space}-{revision}-{uuid4().hex[:12]}.faiss"
                checksum = write_index(index, path)
                snapshots.append((kind, space, revision, version, "flat" if "fallback" in params else algorithm,
                                  path.name, checksum, count, path.stat().st_size))
    with db.connection() as conn:
        with conn.cursor() as cur:
            cur.executemany("""INSERT INTO index_snapshots
                (kind,space,revision,model_version,algorithm,path,digest,vector_count,byte_count)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING""", snapshots)
    return [{"kind": row[0], "space": row[1], "revision": row[2], "algorithm": row[4],
             "vectors": row[7], "bytes": row[8]} for row in snapshots]


def reconcile(db) -> int:
    """Ensure every entry is reapplied by every reader, including missing change events."""
    from .db import vector_change

    with db.connection() as conn:
        entries = conn.execute("SELECT id FROM entries ORDER BY id").fetchall()
        for entry in entries:
            vector_change(conn, entry["id"])
    return len(entries)
