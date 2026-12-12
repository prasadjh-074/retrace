from collections import defaultdict
from dataclasses import dataclass, field
from uuid import UUID

import numpy as np
from psycopg.types.json import Jsonb

from .encoders import MODELS
from .features import Vector
from .index_catalog import compatible, decode_vector


@dataclass
class ObjectView:
    row: dict
    attributes: dict
    vectors: list[Vector]
    attribute_sources: dict[str, str] = field(default_factory=dict)


def write_embeddings(conn, entry_id: UUID, vectors: list[Vector]):
    slots = defaultdict(int)
    for vector in vectors:
        version, dim = MODELS[vector.space]
        values = np.asarray(vector.embedding, dtype="<f4")
        if values.shape != (dim,) or not np.isfinite(values).all():
            raise ValueError("Incompatible embedding dimensions or nonfinite values.")
        key = vector.space, vector.channel
        conn.execute("""INSERT INTO embeddings (entry_id,space,model_version,channel,slot,dim,data)
            VALUES (%s,%s,%s,%s,%s,%s,%s)
            ON CONFLICT (entry_id,space,model_version,channel,slot) DO NOTHING""",
            (entry_id, vector.space, version, vector.channel, slots[key], dim, values.tobytes()))
        slots[key] += 1


def write_attributes(conn, entry_id, attributes: dict) -> None:
    for name, value in attributes.items():
        conn.execute("""INSERT INTO attributes (entry_id,name,source,value) VALUES (%s,%s,'inferred',%s)
            ON CONFLICT (entry_id,name,source) DO UPDATE SET value=excluded.value""", (entry_id, name, Jsonb(value)))


def load_views(conn, ids: set[UUID], *, active: bool = True) -> dict[UUID, ObjectView]:
    if not ids:
        return {}
    rows = conn.execute("""SELECT e.id,e.kind,e.created_by,e.category,e.state,
        f.found_station,f.custody_station,f.found_at,r.description,r.lost_at,r.boarding,r.destination,r.direction
        FROM entries e LEFT JOIN found_items f ON f.entry_id=e.id LEFT JOIN lost_reports r ON r.entry_id=e.id
        WHERE e.id=ANY(%s) AND (NOT %s OR (e.state='open' AND e.expires_at>now()))""", (list(ids), active))
    result = {row["id"]: ObjectView(row, {}, []) for row in rows}
    if not result:
        return result
    ids = list(result)
    for row in conn.execute("""SELECT entry_id,name,value,source FROM attributes WHERE entry_id=ANY(%s)
        ORDER BY CASE source WHEN 'inferred' THEN 1 WHEN 'reported' THEN 2 ELSE 3 END""", (ids,)):
        view = result[row["entry_id"]]
        view.attributes[row["name"]] = row["value"]
        view.attribute_sources[row["name"]] = row["source"]
    for row in conn.execute("SELECT * FROM embeddings WHERE entry_id=ANY(%s) ORDER BY vector_id", (ids,)):
        if compatible(row):
            result[row["entry_id"]].vectors.append(Vector(row["space"], row["channel"], decode_vector(row)))
    return result


def channel_similarity(report: ObjectView, item: ObjectView, space: str, channel: str) -> float | None:
    query = [vector.embedding for vector in report.vectors if vector.space == space and vector.channel == channel]
    gallery = [vector.embedding for vector in item.vectors
               if vector.space == space and vector.channel in {"image", channel}]
    if not query or not gallery:
        return None
    scores = np.stack(query) @ np.stack(gallery).T
    return float(np.clip(scores.max(axis=1).mean(), -1, 1))
