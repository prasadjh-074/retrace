"""Kill a disposable stream consumer after delivery and time real pending-entry recovery."""
import argparse
from dataclasses import asdict
import os
from pathlib import Path
import subprocess
import sys
from time import perf_counter, sleep
from uuid import uuid4

from retrace.benchmark import persist
from retrace.config import Settings
from retrace.db import get_pool
from retrace.events import IDLE_MS, Worker, queue_notification

CHILD = """
import sys, time
from redis import Redis
client = Redis.from_url(sys.argv[1], decode_responses=True)
message = client.xreadgroup(sys.argv[3], "interrupted-consumer", {sys.argv[2]: ">"}, count=1)
print(message[0][1][0][0], flush=True)
time.sleep(60)
"""


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--test-recipient", required=True, help="Existing disposable user on a test database")
    parser.add_argument("--output", default=Path("experiments/recovery.json"), type=Path)
    args = parser.parse_args()
    settings = Settings()
    if settings.smtp_host:
        raise SystemExit("Use the in-app transport for this recovery measurement.")
    settings = settings.model_copy(update={"stream_prefix": f"recovery-{uuid4().hex}"})
    db = get_pool(settings.database_url)
    db.open(wait=True, timeout=8)
    worker = Worker(settings, db)
    worker.ensure_group()
    key = f"recover:{uuid4()}"
    try:
        with db.connection() as conn:
            recipient = conn.execute("SELECT id FROM users WHERE email=%s", (args.test_recipient,)).fetchone()
            if not recipient:
                raise SystemExit("The disposable test recipient does not exist.")
            queue_notification(conn, key=key, kind="recovery_drill", user_id=recipient["id"])
            job = conn.execute("""SELECT o.id FROM outbox o JOIN notifications n ON o.dedupe_key='notify:'||n.id
                WHERE n.event_key=%s""", (key,)).fetchone()["id"]
            conn.execute("UPDATE outbox SET published_at=now() WHERE id=%s", (job,))
        worker.redis.xadd(worker.stream, {"event_id": job})
        child = subprocess.Popen([sys.executable, "-c", CHILD, settings.redis_url, worker.stream, worker.group],
                                 stdout=subprocess.PIPE, text=True)
        try:
            redis_id = child.stdout.readline().strip()
            if not redis_id:
                raise RuntimeError("Test consumer did not receive the message.")
        finally:
            start = perf_counter()
            child.kill()
            child.wait(timeout=5)
        while perf_counter() - start < 26:
            worker.tick(block_ms=100)
            with db.connection() as conn:
                job_state = conn.execute("SELECT finished_at,attempts FROM outbox WHERE id=%s", (job,)).fetchone()
                delivery = conn.execute("SELECT state FROM notifications WHERE event_key=%s", (key,)).fetchone()["state"]
            pending = worker.redis.xpending(worker.stream, worker.group)["pending"]
            if job_state["finished_at"] and delivery == "delivered" and pending == 0:
                persist(args.output, {"schema": 1, "fault": "SIGKILL after Redis delivery and before PostgreSQL commit",
                                      "recovery_seconds": perf_counter() - start, "idle_reclaim_ms": IDLE_MS,
                                      "retry_errors": job_state["attempts"], "pending_after": pending,
                                      "durable_notification_state": delivery})
                print(args.output)
                return
            sleep(.10)
        raise SystemExit("Pending event did not recover within the measurement window.")
    finally:
        worker.redis.delete(worker.stream, worker.dead)
        worker.redis.close()
        db.close()


if __name__ == "__main__":
    main()
