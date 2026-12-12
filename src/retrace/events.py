"""PostgreSQL transactional outbox, Redis transport, and idempotent consumers."""
from email.message import EmailMessage
import json
import logging
import smtplib
import socket
import ssl
from time import monotonic, sleep
from uuid import UUID, uuid4

import psycopg
from prometheus_client import Counter, Gauge, Histogram, start_http_server
from redis import Redis
from redis.exceptions import RedisError, ResponseError

from .db import audit, event, get_pool, vector_change
from .encoders import Encoders
from .features import FeaturePipeline
from .images import sanitize
from .index_catalog import Catalog
from .maintenance import expire
from .matching import Matcher
from .ranking import AcceptancePolicy, Ranker
from .retrieval import write_attributes, write_embeddings
from .store import PrivateStore

log = logging.getLogger(__name__)
EVENTS = Counter("retrace_events", "Worker event outcomes", ["topic", "outcome"])
EMBED = Histogram("retrace_embedding_seconds", "Model inference seconds")
INDEX_BYTES = Gauge("retrace_index_bytes", "Serialized main and estimated delta bytes", ["space"])
INDEX_VECTORS = Gauge("retrace_index_vectors", "Indexed active vectors by namespace", ["space"])
MAX_ATTEMPTS = 5
IDLE_MS = 15000


def queue_notification(conn, *, key: str, kind: str, user_id, report_id=None, item_id=None, claim_id=None):
    notification_id = uuid4()
    row = conn.execute("""INSERT INTO notifications (id,user_id,report_id,item_id,claim_id,event_key,kind)
        VALUES (%s,%s,%s,%s,%s,%s,%s) ON CONFLICT (event_key) DO NOTHING RETURNING id""",
        (notification_id, user_id, report_id, item_id, claim_id, key, kind)).fetchone()
    if row:
        event(conn, "notification.deliver", f"notify:{notification_id}", {"notification_id": str(notification_id)})


def send_notice(settings, recipient: str, notification_id: UUID):
    if not settings.smtp_host:
        return
    if not settings.smtp_sender:
        raise ValueError("SMTP sender is required when SMTP delivery is enabled.")
    message = EmailMessage()
    message["From"] = settings.smtp_sender
    message["To"] = recipient
    message["Subject"] = "RETRACE status update"
    message["Message-ID"] = f"<{notification_id}@retrace.local>"
    message.set_content("You have a new RETRACE update. Sign in to view the details.")
    with smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=8) as client:
        client.starttls(context=ssl.create_default_context())
        if settings.smtp_username and settings.smtp_password:
            client.login(settings.smtp_username, settings.smtp_password.get_secret_value())
        client.send_message(message)


class Worker:
    def __init__(self, settings, db, store=None, *, pipeline=None):
        self.settings = settings
        self.db = db
        self.store = store or PrivateStore(settings)
        self.redis = Redis.from_url(settings.redis_url, decode_responses=True, socket_timeout=3,
                                    socket_connect_timeout=2)
        self.stream = settings.stream_prefix + ":jobs"
        self.dead = settings.stream_prefix + ":dead"
        self.group = "processors-v1"
        self.consumer = f"{socket.gethostname()}-{uuid4().hex[:8]}"
        self.claim_cursor = "0-0"
        self.text_encoding = f"v2:{settings.translation_mode}"
        self.pipeline = pipeline or FeaturePipeline(
            Encoders(settings.device, translation_mode=settings.translation_mode),
            visual=settings.visual_enabled, regions=settings.region_features, ocr=settings.ocr_enabled,
        )
        catalog = Catalog(db, settings.faiss_threads, settings.snapshot_dir, settings.main_refine_k)
        policy = (AcceptancePolicy(**json.loads(settings.acceptance_policy_path.read_text()))
                  if settings.acceptance_policy_path else AcceptancePolicy())
        self.matcher = Matcher(catalog, Ranker(settings.ranker_dir, settings.ranking_weights, acceptance=policy),
                               settings.candidate_k)
        self.actions = {
            "found.registered": self.registered, "report.registered": self.registered,
            "embed.requested": self.embed, "index.updated": self.index_updated,
            "match.forward": self.forward, "match.reverse": self.reverse,
            "candidate.matched": self.candidate, "notification.deliver": self.deliver,
            "blob.delete": self.delete_blob,
        }

    def ensure_group(self):
        try:
            self.redis.xgroup_create(self.stream, self.group, id="0-0", mkstream=True)
        except ResponseError as exc:
            if "BUSYGROUP" not in str(exc):
                raise

    def publish(self):
        with self.db.connection() as conn:
            rows = conn.execute("""SELECT id FROM outbox WHERE finished_at IS NULL AND dead_at IS NULL
                AND run_after<=now() AND (published_at IS NULL OR published_at<now()-interval '20 sec')
                ORDER BY id LIMIT 40 FOR UPDATE SKIP LOCKED""").fetchall()
            for row in rows:
                self.redis.xadd(self.stream, {"event_id": row["id"]}, maxlen=50000, approximate=True)
                conn.execute("UPDATE outbox SET published_at=now() WHERE id=%s", (row["id"],))
            dead = conn.execute("""SELECT id,topic,error_kind FROM outbox WHERE dead_at IS NOT NULL
                AND dead_relayed_at IS NULL ORDER BY id LIMIT 25 FOR UPDATE SKIP LOCKED""").fetchall()
            for row in dead:
                self.redis.xadd(self.dead, {"event_id": row["id"], "topic": row["topic"],
                                           "error_kind": row["error_kind"]}, maxlen=10000, approximate=True)
                conn.execute("UPDATE outbox SET dead_relayed_at=now() WHERE id=%s", (row["id"],))

    def registered(self, conn, data):
        entry = data["entry_id"]
        event(conn, "embed.requested", f"embed:{entry}", data)

    def embed(self, conn, data):
        entry_id = UUID(data["entry_id"])
        entry = conn.execute("""SELECT e.*,r.description,f.custody_station FROM entries e
            LEFT JOIN lost_reports r ON r.entry_id=e.id LEFT JOIN found_items f ON f.entry_id=e.id
            WHERE e.id=%s AND e.expires_at>now() FOR UPDATE OF e""", (entry_id,)).fetchone()
        if not entry or entry["state"] != "pending":
            return
        photos = conn.execute("SELECT id,object_key FROM photos WHERE entry_id=%s ORDER BY id", (entry_id,)).fetchall()
        images = [sanitize(self.store.get(photo["object_key"])).image for photo in photos]
        text = self._report_description(conn, entry) if entry["kind"] == "report" else ""
        with EMBED.time():
            bundle = self.pipeline.encode(images, text)
        if not bundle.vectors:
            raise ValueError("The entry has no usable modality.")
        if entry["kind"] == "report":
            bundle.inferred["search_text_encoding"] = self.text_encoding
        write_embeddings(conn, entry_id, bundle.vectors)
        write_attributes(conn, entry_id, bundle.inferred)
        for photo, digest in zip(photos, bundle.hashes):
            conn.execute("UPDATE photos SET perceptual_hash=%s WHERE id=%s", (digest, photo["id"]))
        conn.execute("UPDATE entries SET state='open' WHERE id=%s", (entry_id,))
        revision = vector_change(conn, entry_id)
        event(conn, "index.updated", f"index:{revision}", {"entry_id": str(entry_id), "kind": entry["kind"]})
        audit(conn, "embedding.ready", entity=entry_id, station=entry["custody_station"])

    def index_updated(self, conn, data):
        self.matcher.catalog.candidates(data["kind"], [], 1)
        for key, values in self.matcher.catalog.stats().items():
            INDEX_BYTES.labels(key).set(values["index_bytes_estimate"])
            INDEX_VECTORS.labels(key).set(values["vectors"])
        topic = "match.forward" if data["kind"] == "report" else "match.reverse"
        event(conn, topic, f"{topic}:{data['entry_id']}", data)

    def _report_description(self, conn, entry):
        fields = conn.execute("""SELECT value FROM attributes WHERE entry_id=%s AND source='reported'
            ORDER BY name""", (entry["id"],))
        category = entry["category"] if entry["category"] != "other" else ""
        return " ".join(filter(None, (entry["description"], category, *(row["value"] for row in fields))))

    def _refresh_report_text(self, conn, entry_id):
        # Keep gallery and reference-image vectors intact across a text adapter upgrade.
        row = conn.execute("""SELECT e.id,e.category,r.description,a.value AS encoding
            FROM entries e JOIN lost_reports r ON r.entry_id=e.id
            LEFT JOIN attributes a ON a.entry_id=e.id AND a.name='search_text_encoding' AND a.source='inferred'
            WHERE e.id=%s AND e.state='open' AND e.expires_at>now() FOR UPDATE OF e""", (entry_id,)).fetchone()
        if not row or row["encoding"] == self.text_encoding:
            return
        text = self._report_description(conn, row)
        inferred = {"search_text_encoding": self.text_encoding}
        if text:
            with EMBED.time():
                bundle = self.pipeline.encode([], text)
            if not bundle.vectors:
                raise ValueError("The report description has no usable text embedding.")
            conn.execute("DELETE FROM embeddings WHERE entry_id=%s AND space='semantic' AND channel='text'", (entry_id,))
            write_embeddings(conn, entry_id, bundle.vectors)
            conn.execute("""DELETE FROM attributes WHERE entry_id=%s AND name='query_color'
                            AND source='inferred'""", (entry_id,))
            inferred.update(bundle.inferred)
            vector_change(conn, entry_id)
        write_attributes(conn, entry_id, inferred)

    def forward(self, conn, data):
        entry_id = UUID(data["entry_id"])
        self._refresh_report_text(conn, entry_id)
        self.matcher.forward(conn, entry_id)

    def reverse(self, conn, data):
        self.matcher.reverse(conn, UUID(data["entry_id"]))

    def candidate(self, conn, data):
        report, item = data["report_id"], data["item_id"]
        row = conn.execute("""SELECT e.created_by FROM candidate_matches m
            JOIN entries e ON e.id=m.report_id JOIN entries f ON f.id=m.item_id
            WHERE m.report_id=%s AND m.item_id=%s AND m.state<>'no_reliable_match'
                AND e.state='open' AND f.state='open' AND e.expires_at>now() AND f.expires_at>now()""",
            (report, item)).fetchone()
        if row:
            queue_notification(conn, key=f"candidate:{report}:{item}", kind="candidate",
                               user_id=row["created_by"], report_id=report, item_id=item)
            audit(conn, "candidate.matched", entity=item)

    def deliver(self, conn, data):
        notification_id = UUID(data["notification_id"])
        row = conn.execute("""SELECT n.state,u.email,u.active FROM notifications n JOIN users u ON u.id=n.user_id
            WHERE n.id=%s FOR UPDATE OF n""", (notification_id,)).fetchone()
        if row and row["state"] == "queued":
            if row["active"]:
                send_notice(self.settings, row["email"], notification_id)
            conn.execute("UPDATE notifications SET state=%s,delivered_at=now() WHERE id=%s",
                         ("delivered" if row["active"] else "failed", notification_id))

    def delete_blob(self, conn, data):
        self.store.delete(data["object_key"])

    def process(self, event_id: int):
        topic = "missing"
        try:
            with self.db.connection() as conn:
                job = conn.execute("""SELECT * FROM outbox WHERE id=%s AND finished_at IS NULL
                    AND dead_at IS NULL AND run_after<=now() FOR UPDATE""", (event_id,)).fetchone()
                if not job:
                    return
                topic = job["topic"]
                self.actions[topic](conn, job["payload"])
                conn.execute("UPDATE outbox SET finished_at=now() WHERE id=%s", (event_id,))
            EVENTS.labels(topic, "success").inc()
        except Exception as exc:
            kind = type(exc).__name__
            log.warning("Event %s (%s) failed (%s).", event_id, topic, kind)
            with self.db.connection() as conn:
                job = conn.execute("""SELECT * FROM outbox WHERE id=%s AND finished_at IS NULL AND dead_at IS NULL
                    FOR UPDATE""", (event_id,)).fetchone()
                if not job:
                    return
                attempts = job["attempts"] + 1
                dead = attempts >= MAX_ATTEMPTS
                conn.execute("""UPDATE outbox SET attempts=%s,error_kind=%s,published_at=NULL,
                    run_after=now()+make_interval(secs=>%s),dead_at=CASE WHEN %s THEN now() END WHERE id=%s""",
                    (attempts, kind, min(300, 2 ** attempts), dead, event_id))
                if dead and topic == "embed.requested":
                    entry_id = job["payload"]["entry_id"]
                    conn.execute("UPDATE entries SET state='failed' WHERE id=%s AND state='pending'", (entry_id,))
                    item = conn.execute("SELECT custody_station FROM found_items WHERE entry_id=%s", (entry_id,)).fetchone()
                    audit(conn, "embedding.failed", entity=entry_id, station=item["custody_station"] if item else None)
                elif dead and topic == "notification.deliver":
                    conn.execute("UPDATE notifications SET state='failed' WHERE id=%s AND state='queued'",
                                 (job["payload"]["notification_id"],))
            EVENTS.labels(topic, "dead" if dead else "retry").inc()

    def tick(self, block_ms: int = 400):
        self.publish()
        old = self.redis.xautoclaim(self.stream, self.group, self.consumer, IDLE_MS,
                                   start_id=self.claim_cursor, count=8)
        self.claim_cursor = old[0]
        pending = old[1]
        if not pending:
            fresh = self.redis.xreadgroup(self.group, self.consumer, {self.stream: ">"}, count=8,
                                          block=block_ms or None)
            pending = fresh[0][1] if fresh else []
        for redis_id, data in pending:
            try:
                event_id = int(data.get("event_id", ""))
            except ValueError:
                pass
            else:
                self.process(event_id)
            self.redis.xack(self.stream, self.group, redis_id)
        return len(pending)


def run(settings):
    db = get_pool(settings.database_url)
    db.open(wait=True, timeout=8)
    try:
        with psycopg.connect(settings.database_url, autocommit=True) as lock:
            if not lock.execute("SELECT pg_try_advisory_lock(1366593822)").fetchone()[0]:
                raise SystemExit("A RETRACE worker already owns this database.")
            worker = Worker(settings, db)
            start_http_server(settings.metrics_port, addr=settings.metrics_bind)
            last_retention = monotonic()
            while True:
                try:
                    lock.execute("SELECT 1")
                    if monotonic() - last_retention >= 60:
                        expire(db)
                        worker.matcher.catalog.candidates("found", [], 1)
                        last_retention = monotonic()
                    worker.ensure_group()
                    worker.tick()
                except RedisError as exc:
                    log.warning("Redis unavailable (%s), PostgreSQL outbox retained.", type(exc).__name__)
                    sleep(2)
    finally:
        db.close()
