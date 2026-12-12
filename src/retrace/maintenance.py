"""Retention jobs remove sensitive payloads and enqueue idempotent blob deletion."""
from datetime import UTC, datetime, timedelta

from .db import audit, event, vector_change


def queue_blob_delete(conn, key):
    if key:
        event(conn, "blob.delete", f"delete:{key}", {"object_key": key})


def expire(db, batch: int = 100) -> dict:
    with db.connection() as conn:
        entries = conn.execute("""SELECT id,state FROM entries WHERE expires_at<=now() AND state<>'expired'
            ORDER BY id LIMIT %s FOR UPDATE SKIP LOCKED""", (batch,)).fetchall()
        for row in entries:
            entry = row["id"]
            photos = conn.execute("DELETE FROM photos WHERE entry_id=%s RETURNING object_key,preview_key", (entry,))
            for photo in photos:
                for key in photo.values():
                    queue_blob_delete(conn, key)
            conn.execute("DELETE FROM embeddings WHERE entry_id=%s", (entry,))
            conn.execute("DELETE FROM attributes WHERE entry_id=%s", (entry,))
            conn.execute("UPDATE lost_reports SET description='',lost_at=NULL,boarding=NULL,destination=NULL,direction=NULL "
                         "WHERE entry_id=%s", (entry,))
            conn.execute("UPDATE claims SET status='withdrawn' WHERE status IN ('submitted','approved') "
                         "AND (report_id=%s OR item_id=%s)", (entry, entry))
            conn.execute("UPDATE entries SET state='expired' WHERE id=%s", (entry,))
            vector_change(conn, entry)
            audit(conn, "entry.expired", entity=entry)
        stale = conn.execute("""DELETE FROM ownership_evidence WHERE id IN (
            SELECT id FROM ownership_evidence WHERE expires_at<=now() ORDER BY expires_at LIMIT %s
            FOR UPDATE SKIP LOCKED) RETURNING object_key""", (batch,)).fetchall()
        for row in stale:
            queue_blob_delete(conn, row["object_key"])
        conn.execute("DELETE FROM sessions WHERE expires_at<=now()")
        conn.execute("DELETE FROM rate_windows WHERE window_start<extract(epoch FROM now()-interval '2 days')")
    return {"expired_entries": len(entries), "expired_evidence": len(stale)}


def orphan_blobs(db, store, *, apply: bool = False):
    """Find unreferenced objects older than a day, after uploads have settled."""
    orphaned = 0
    cutoff = datetime.now(UTC) - timedelta(days=1)
    paginator = store.client.get_paginator("list_objects_v2")
    for page in paginator.paginate(Bucket=store.bucket):
        keys = [item["Key"] for item in page.get("Contents", []) if item["LastModified"] < cutoff]
        if not keys:
            continue
        with db.connection() as conn:
            rows = conn.execute("""SELECT object_key AS key FROM photos WHERE object_key=ANY(%s)
                UNION SELECT preview_key FROM photos WHERE preview_key=ANY(%s)
                UNION SELECT object_key FROM ownership_evidence WHERE object_key=ANY(%s)""",
                (keys, keys, keys))
            missing = set(keys) - {row["key"] for row in rows}
            orphaned += len(missing)
            if apply:
                for key in missing:
                    queue_blob_delete(conn, key)
    return {"orphaned_objects": orphaned, "deletion_queued": apply}
