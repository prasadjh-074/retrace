"""Disposable-service tests. Pretrained inference is covered by the model smoke and browser run."""
from datetime import UTC, datetime
from io import BytesIO
import json
import os
from uuid import uuid4

from fastapi.testclient import TestClient
import numpy as np
from PIL import Image
import pytest
from redis import Redis
from redis.exceptions import RedisError

from retrace.api import create_app
from retrace.cli import retry_job
from retrace.compaction import compact
from retrace.config import Settings
from retrace.db import event, migrate, vector_change
from retrace.events import MAX_ATTEMPTS, Worker, queue_notification
from retrace.features import Bundle, Vector
from retrace.index_catalog import Catalog
from retrace.inventory import clean_uploads
from retrace.security import insert_user
from retrace.store import PrivateStore

pytestmark = pytest.mark.integration
PASSWORD = "verified local integration passphrase"


class FixtureEmbeddings:
    def encode(self, images, text=""):
        # A deterministic fake isolates protocol behavior. The runtime always uses real Encoders.
        vector = np.eye(1, 512, dtype=np.float32)[0]
        return Bundle([Vector("semantic", "image" if images else "text", vector)],
                      {"color": "red", "quality": [{"score": .9}]}, ["b0" * 8 for _ in images])


@pytest.fixture
def services(tmp_path):
    if not os.getenv("RETRACE_TEST_INTEGRATION"):
        pytest.skip("Set RETRACE_TEST_INTEGRATION in an isolated service environment.")
    settings = Settings(snapshot_dir=tmp_path, stream_prefix=f"test-{uuid4().hex}")
    migrate(settings.database_url)
    store = PrivateStore(settings)
    store.initialize_bucket(create=True)
    with TestClient(create_app(settings, object_store=store)) as api:
        db = api.app.state.db
        worker = Worker(settings, db, store, pipeline=FixtureEmbeddings())
        worker.ensure_group()
        try:
            yield api, worker, db
        finally:
            worker.redis.delete(worker.stream, worker.dead)
            worker.redis.close()


def user(api, db, role="passenger", station=None):
    email = f"test-{uuid4().hex}@example.test"
    with db.connection() as conn:
        created = insert_user(conn, email, PASSWORD, "Integration account", role, station)
    response = api.post("/api/auth/login", json={"email": email, "password": PASSWORD})
    assert response.status_code == 200, response.text
    return {"Authorization": f"Bearer {response.json()['token']}"}, created["id"]


def upload(metadata, photos=False):
    data = {"metadata": json.dumps(metadata)}
    if not photos:
        return {"data": data}
    photo = BytesIO()
    Image.new("RGB", (96, 96), "#e73114").save(photo, "JPEG")
    return {"data": data, "files": [("photos", ("test.jpg", photo.getvalue(), "image/jpeg"))]}


def pump(worker, condition):
    for _ in range(35):
        if condition():
            return
        worker.tick(block_ms=2)
    pytest.fail("The worker did not reach the expected state.")


def test_postgres_minio_redis_reverse_match_and_human_release(services):
    client, worker, db = services
    passenger, _ = user(client, db)
    stranger, _ = user(client, db)
    station, _ = user(client, db, "operator", "MAJ")
    other_station, _ = user(client, db, "operator", "MGR")
    assert client.get("/readyz").status_code == 200
    assert client.get("/api/claims").status_code == 401
    context = {"description": "My red electronics accessory", "category": "electronics", "boarding": "MAJ"}
    report = client.post("/api/reports", headers={**passenger, "Idempotency-Key": str(uuid4())}, **upload(context))
    assert report.status_code == 202, report.text
    report_id = report.json()["id"]
    pump(worker, lambda: client.get(f"/api/reports/{report_id}/matches", headers=passenger).json()["report_state"] == "open")
    assert client.get(f"/api/reports/{report_id}/matches", headers=stranger).status_code == 404

    asset = {"category": "electronics", "station": "MAJ", "counter": "A1", "found_at": datetime.now(UTC).isoformat(),
             "publish_preview": True}
    headers = {**station, "Idempotency-Key": str(uuid4())}
    assert client.post("/api/found", headers={**passenger, "Idempotency-Key": str(uuid4())},
                       **upload(asset, True)).status_code == 403
    found = client.post("/api/found", headers=headers, **upload(asset, True))
    assert found.status_code == 202, found.text
    item_id = found.json()["id"]
    replay = client.post("/api/found", headers=headers, **upload(asset, True)).json()
    assert replay["duplicate"] and replay["id"] == item_id
    assert client.post("/api/found", headers=headers, **upload({**asset, "counter": "B1"}, True)).status_code == 409
    assert client.get(f"/api/found/{item_id}/qr", headers=station).headers["content-type"] == "image/png"

    def candidates():
        return client.get(f"/api/reports/{report_id}/matches", headers=passenger).json()["candidates"]

    pump(worker, lambda: any(item["item_id"] == item_id for item in candidates()))
    photo_id = next(item["photo_id"] for item in candidates() if item["item_id"] == item_id)
    link = client.get(f"/api/photos/{photo_id}/link", headers=passenger)
    assert link.status_code == 200 and "variant=preview" in link.json()["url"]
    assert client.get(link.json()["url"], headers=passenger).status_code == 200
    assert client.get(link.json()["url"], headers=stranger).status_code == 404
    assert client.get(f"/api/photos/{photo_id}/link", headers=other_station).status_code == 404

    content = {"report_id": report_id, "item_id": item_id, "evidence": "A private internal tag spells K9-28."}
    assert client.post("/api/claims", headers=stranger, **upload(content)).status_code == 404
    claim = client.post("/api/claims", headers=passenger, **upload(content, True))
    assert claim.status_code == 201, claim.text
    claim_id = claim.json()["id"]
    path = f"/api/claims/{claim_id}"
    assert client.get(path + "/evidence", headers=passenger).status_code == 403
    assert client.get(path + "/evidence", headers=other_station).status_code == 404
    evidence = client.get(path + "/evidence", headers=station).json()
    url = next(rec["photo_url"] for rec in evidence if rec["photo"])
    assert client.get(url, headers=station).status_code == 200
    assert client.get(url, headers=passenger).status_code == 403
    review = {"decision": "approved", "note": "Inspected hidden identity tag in person.", "verified_in_person": False}
    release = {"note": "Identity checked at station counter.", "recipient_verified": True}
    assert client.post(path + "/review", headers=station, json=review).status_code == 422
    assert client.post(path + "/release", headers=station, json=release).status_code == 409
    assert client.post(path + "/review", headers=passenger, json={**review, "verified_in_person": True}).status_code == 403
    verified = client.post(path + "/review", headers=station, json={**review, "verified_in_person": True})
    assert verified.status_code == 200, verified.text
    assert client.post(path + "/release", headers=station, json=release).json()["status"] == "released"
    assert all(item["item_id"] != item_id for item in candidates())
    assert client.get(link.json()["url"], headers=passenger).status_code == 404
    pump(worker, lambda: any(note["kind"] == "claim_released" for note in
                             client.get("/api/notifications", headers=passenger).json()))
    with db.connection() as conn:
        assert conn.execute("SELECT state FROM entries WHERE id=%s", (item_id,)).fetchone()["state"] == "collected"
        assert conn.execute("SELECT count(*) AS n FROM custody_history WHERE item_id=%s AND action='released'",
                            (item_id,)).fetchone()["n"] == 1


def test_outbox_survives_redis_outage_and_delivery_retries(services, monkeypatch):
    client, worker, db = services
    _, user_id = user(client, db)
    key = f"fault-test:{uuid4()}"
    with db.connection() as conn:
        queue_notification(conn, key=key, kind="fault_test", user_id=user_id)
        job = conn.execute("""SELECT o.id FROM outbox o JOIN notifications n ON o.dedupe_key='notify:'||n.id
                              WHERE n.event_key=%s""", (key,)).fetchone()["id"]
    real = worker.redis
    worker.redis = Redis(host="127.0.0.1", port=1, socket_connect_timeout=.1, socket_timeout=.1)
    try:
        with pytest.raises(RedisError):
            worker.publish()
    finally:
        worker.redis.close()
        worker.redis = real
    with db.connection() as conn:
        assert conn.execute("SELECT published_at FROM outbox WHERE id=%s", (job,)).fetchone()["published_at"] is None

    def unavailable(*args):
        raise OSError("Injected transient delivery failure")
    monkeypatch.setattr("retrace.events.send_notice", unavailable)
    for attempt in range(MAX_ATTEMPTS):
        worker.process(job)
        with db.connection() as conn:
            conn.execute("UPDATE outbox SET run_after=now() WHERE id=%s", (job,))
    worker.publish()
    assert worker.redis.xlen(worker.dead) >= 1
    with db.connection() as conn:
        assert conn.execute("SELECT state FROM notifications WHERE event_key=%s", (key,)).fetchone()["state"] == "failed"
    monkeypatch.setattr("retrace.events.send_notice", lambda *args: None)
    assert retry_job(db, job)["queued"]
    worker.process(job)
    worker.process(job)
    with db.connection() as conn:
        assert conn.execute("SELECT state FROM notifications WHERE event_key=%s", (key,)).fetchone()["state"] == "delivered"


def test_corrupt_snapshot_rebuilds_from_authoritative_vectors(services):
    client, worker, db = services
    station, _ = user(client, db, "operator", "MAJ")
    payload = {"station": "MAJ", "counter": "recovery", "found_at": datetime.now(UTC).isoformat()}
    response = client.post("/api/found", headers={**station, "Idempotency-Key": str(uuid4())}, **upload(payload, True))
    assert response.status_code == 202
    from uuid import UUID
    item_id = UUID(response.json()["id"])
    def find():
        with db.connection() as conn:
            return conn.execute("SELECT state FROM entries WHERE id=%s", (item_id,)).fetchone()["state"]
    pump(worker, lambda: find() == "open")
    snapshots = compact(db, worker.settings.snapshot_dir, "flat")
    assert len(snapshots) == 4
    for path in worker.settings.snapshot_dir.glob("*.faiss"):
        path.write_bytes(b"corrupt")
    rebuilt = Catalog(db, snapshots=worker.settings.snapshot_dir)
    probe = [Vector("semantic", "text", np.eye(1, 512, dtype=np.float32)[0])]
    assert item_id in rebuilt.candidates("found", probe, 50)
    with db.connection() as conn:
        conn.execute("UPDATE entries SET state='expired' WHERE id=%s", (item_id,))
        vector_change(conn, item_id)
    assert item_id not in rebuilt.candidates("found", probe, 50)


def test_rejects_bad_photos_rate_limits_and_revokes_session(services):
    from fastapi import HTTPException
    from retrace.security import rate_limit

    client, _, db = services
    staff, _ = user(client, db, "operator", "MAJ")
    metadata = {"station": "MAJ", "counter": "bad photo", "found_at": datetime.now(UTC).isoformat()}
    failed = client.post("/api/found", headers={**staff, "Idempotency-Key": str(uuid4())},
                         data={"metadata": json.dumps(metadata)}, files={"photos": ("fake.png", b"corrupt", "image/png")})
    assert failed.status_code == 422
    oversized = client.post("/api/found", headers={**staff, "Idempotency-Key": str(uuid4()),
                                                   "Content-Length": str(35 * 1024 * 1024)}, content=b"small")
    assert oversized.status_code == 413
    bucket = f"test-{uuid4()}"
    rate_limit(db, bucket, "test passenger", 1, 86400)
    with pytest.raises(HTTPException) as limited:
        rate_limit(db, bucket, "test passenger", 1, 86400)
    assert limited.value.status_code == 429
    assert client.post("/api/auth/logout", headers=staff).status_code == 204
    assert client.get("/api/auth/me", headers=staff).status_code == 401
