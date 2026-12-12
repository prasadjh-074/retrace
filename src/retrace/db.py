from hashlib import sha256
from pathlib import Path

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from psycopg_pool import ConnectionPool


def get_pool(url: str) -> ConnectionPool:
    return ConnectionPool(
        url, kwargs={"row_factory": dict_row, "connect_timeout": 4}, open=False,
        min_size=1, max_size=10, timeout=5, check=ConnectionPool.check_connection,
    )


def migrate(url: str, path: Path = Path("migrations")) -> list[str]:
    scripts = sorted(path.glob("[0-9][0-9][0-9]_*.sql"))
    if not scripts:
        raise ValueError(f"No migrations found in {path}.")
    applied = []
    with psycopg.connect(url) as conn:
        conn.execute("SELECT pg_advisory_xact_lock(1366593821)")
        conn.execute("""CREATE TABLE IF NOT EXISTS schema_migrations (
                        name text PRIMARY KEY, checksum text NOT NULL, applied_at timestamptz DEFAULT now()
                        )""")
        for script in scripts:
            payload = script.read_bytes()
            digest = sha256(payload).hexdigest()
            current = conn.execute("SELECT checksum FROM schema_migrations WHERE name=%s", (script.name,)).fetchone()
            if current:
                if current[0] != digest:
                    raise ValueError(f"Applied migration was modified: {script.name}")
                continue
            conn.execute(payload.decode())
            conn.execute("INSERT INTO schema_migrations (name,checksum) VALUES (%s,%s)", (script.name, digest))
            applied.append(script.name)
    return applied


def event(conn, topic: str, key: str, payload: dict) -> None:
    conn.execute("""INSERT INTO outbox (topic,dedupe_key,payload) VALUES (%s,%s,%s)
                    ON CONFLICT (dedupe_key) DO NOTHING""", (topic, key, Jsonb(payload)))


def audit(conn, action: str, actor=None, entity=None, station=None) -> None:
    conn.execute("INSERT INTO audit_logs (action,actor_id,entity_id,station_code) VALUES (%s,%s,%s,%s)",
                 (action, actor, entity, station))


def vector_change(conn, entry_id) -> int:
    # This row lock serializes the revision allocation through transaction commit.
    revision = conn.execute("UPDATE vector_clock SET revision=revision+1 RETURNING revision").fetchone()["revision"]
    conn.execute("INSERT INTO vector_changes VALUES (%s,%s)", (revision, entry_id))
    return revision
