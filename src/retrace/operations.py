from datetime import UTC, datetime
import json
from time import monotonic
from uuid import UUID, uuid4

import anyio
from botocore.exceptions import BotoCoreError, ClientError
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse
from prometheus_client import Gauge
from redis import Redis
from redis.exceptions import RedisError

from .db import event
from .inventory import Passenger, Viewer
from .security import roles, token_digest, rate_limit

router = APIRouter(prefix="/api")
DEPTH = Gauge("retrace_outbox_depth", "Authoritative outbox records", ["state"])
INVENTORY = Gauge("retrace_inventory", "Inventory records by state", ["state"])
NOTICES = Gauge("retrace_notifications", "Notification records by delivery state", ["state"])


def metrics_counts(conn):
    queue = conn.execute("""SELECT count(*) FILTER (WHERE finished_at IS NULL AND dead_at IS NULL) AS queued,
        count(*) FILTER (WHERE dead_at IS NOT NULL) AS dead,
        count(*) FILTER (WHERE finished_at IS NOT NULL) AS processed,
        COALESCE(extract(epoch FROM now()-min(created_at) FILTER (WHERE finished_at IS NULL AND dead_at IS NULL)),0)
            ::double precision AS oldest_seconds FROM outbox""").fetchone()
    inventory = conn.execute("""SELECT state,count(*) AS n FROM entries WHERE kind='found' GROUP BY state""").fetchall()
    notices = conn.execute("SELECT state,count(*) AS n FROM notifications GROUP BY state").fetchall()
    for state in ("queued", "dead", "processed"):
        DEPTH.labels(state).set(queue[state])
    for gauge, rows, states in ((INVENTORY, inventory, ("open", "pending", "expired", "failed", "collected")),
                                (NOTICES, notices, ("queued", "delivered", "failed"))):
        counts = {row["state"]: row["n"] for row in rows}
        for state in states:
            gauge.labels(state).set(counts.get(state, 0))
    return queue, inventory, notices


@router.get("/ops/overview", dependencies=[Depends(roles("admin"))])
def overview(request: Request):
    state = request.app.state
    with state.db.connection() as conn:
        queue, inventory, alerts = metrics_counts(conn)
        stations = conn.execute("""SELECT s.code,s.name,count(e.id) FILTER (WHERE e.state='open') AS available,
            count(e.id) FILTER (WHERE e.state='pending') AS processing,
            count(e.id) FILTER (WHERE e.state='collected') AS collected
            FROM stations s LEFT JOIN found_items f ON f.custody_station=s.code
            LEFT JOIN entries e ON e.id=f.entry_id GROUP BY s.code,s.name ORDER BY available DESC,s.code""").fetchall()
        claims = conn.execute("SELECT count(*) AS n FROM claims WHERE status='submitted'").fetchone()["n"]
        snapshots = conn.execute("""SELECT DISTINCT ON (kind,space) kind,space,revision,algorithm,vector_count,byte_count,created_at
            FROM index_snapshots ORDER BY kind,space,revision DESC""").fetchall()
        # Scraped worker gauges report live resident state; this DB query reports active embedding counts.
        embeddings = conn.execute("""SELECT e.kind,b.space,count(*) AS vectors,sum(octet_length(b.data)) AS raw_bytes
            FROM embeddings b JOIN entries e ON e.id=b.entry_id WHERE e.state='open' AND e.expires_at>now()
            GROUP BY e.kind,b.space""").fetchall()
        activity = conn.execute("""SELECT id,action,station_code,occurred_at FROM audit_logs ORDER BY id DESC LIMIT 25""").fetchall()
        dead_letters = conn.execute("""SELECT id,topic,error_kind,attempts,dead_at FROM outbox
                                       WHERE dead_at IS NOT NULL ORDER BY dead_at DESC LIMIT 20""").fetchall()
        ingestion = conn.execute("""SELECT date_trunc('hour',finished_at) AS hour,
            count(*) AS embeddings FROM outbox WHERE topic='embed.requested' AND finished_at > now()-interval '24 hours'
            GROUP BY hour ORDER BY hour""").fetchall()
    health = {"postgres": "ready"}
    transport = Redis.from_url(state.settings.redis_url, socket_timeout=.6, socket_connect_timeout=.6)
    try:
        health["redis"] = "ready" if transport.ping() else "degraded"
    except RedisError:
        health["redis"] = "degraded"
    finally:
        transport.close()
    try:
        state.store.initialize_bucket()
        health["storage"] = "ready"
    except (BotoCoreError, ClientError):
        health["storage"] = "degraded"
    return {"health": health, "queue": queue, "inventory": inventory, "stations": stations, "alerts": alerts,
            "pending_claims": claims, "snapshots": snapshots, "embeddings": embeddings, "activity": activity,
            "ingestion": ingestion, "dead_letters": dead_letters}


@router.get("/ops/experiments", dependencies=[Depends(roles("admin"))])
def experiments(request: Request):
    directory = request.app.state.settings.artifact_dir
    runs = {}
    for name in ("systems", "systems-million", "systems-refined", "quality", "load", "recovery"):
        path = directory / (name + ".json")
        try:
            if path.stat().st_size > 4 * 1024 * 1024:
                continue
            runs[name] = json.loads(path.read_text())
        except (OSError, ValueError):
            continue
    return runs


@router.get("/notifications")
def notifications(request: Request, user: Passenger):
    with request.app.state.db.connection() as conn:
        return conn.execute("""SELECT id,kind,report_id,item_id,claim_id,created_at,read_at FROM notifications
            WHERE user_id=%s AND state='delivered' ORDER BY created_at DESC LIMIT 50""", (user.id,)).fetchall()


@router.post("/notifications/{notification_id}/read")
def mark_read(notification_id: UUID, request: Request, user: Passenger):
    with request.app.state.db.connection() as conn:
        row = conn.execute("UPDATE notifications SET read_at=now() WHERE id=%s AND user_id=%s RETURNING id",
                           (notification_id, user.id)).fetchone()
        if not row:
            raise HTTPException(404, "Notification not found.")
    return {"status": "read"}


@router.post("/reports/{report_id}/search", status_code=202)
def refresh_match(report_id: UUID, request: Request, user: Passenger):
    db = request.app.state.db
    rate_limit(db, "search", str(user.id), 30, 3600)
    with db.connection() as conn:
        report = conn.execute("""SELECT state FROM entries WHERE id=%s AND created_by=%s AND kind='report'
                                  AND expires_at>now()""", (report_id, user.id)).fetchone()
        if not report:
            raise HTTPException(404, "Report not found.")
        if report["state"] != "open":
            raise HTTPException(409, "Search can run once the report is indexed.")
        event(conn, "match.forward", f"refresh:{report_id}:{uuid4()}", {"entry_id": str(report_id)})
    return {"status": "queued"}


@router.get("/events")
async def stream(request: Request, user: Viewer):
    db = request.app.state.db
    await anyio.to_thread.run_sync(rate_limit, db, "sse", str(user.id), 60, 3600)
    digest = token_digest(request.headers["Authorization"].split(maxsplit=1)[1])

    def update():
        with db.connection() as conn:
            allowed = conn.execute("""SELECT 1 FROM sessions s JOIN users u ON u.id=s.user_id
                WHERE s.token_hash=%s AND s.expires_at>now() AND u.active""", (digest,)).fetchone()
            if not allowed:
                return None
            if user.role == "passenger":
                return conn.execute("""SELECT e.state, e.id::text AS id,
                    (SELECT max(m.generated_at) FROM candidate_matches m WHERE m.report_id=e.id) AS matches,
                    (SELECT max(c.reviewed_at) FROM claims c WHERE c.report_id=e.id) AS review,
                    (SELECT max(n.delivered_at) FROM notifications n WHERE n.report_id=e.id AND n.user_id=%s) AS notice
                    FROM entries e WHERE e.created_by=%s ORDER BY e.created_at DESC LIMIT 35""",
                    (user.id, user.id)).fetchall()
            return conn.execute("""SELECT max(id) AS last_id FROM audit_logs
                 WHERE %s='admin' OR station_code=%s""", (user.role, user.station_code)).fetchone()

    async def iterator():
        previous = None
        started = monotonic()
        while monotonic() - started < 180 and not await request.is_disconnected():
            value = await anyio.to_thread.run_sync(update)
            if value is None:
                break
            if value != previous:
                previous = value
                payload = json.dumps({"updated_at": datetime.now(UTC).isoformat()})
                yield f"event: update\ndata: {payload}\n\n"
            else:
                yield ": heartbeat\n\n"
            await anyio.sleep(3)

    return StreamingResponse(iterator(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache, no-store", "X-Accel-Buffering": "no"})
