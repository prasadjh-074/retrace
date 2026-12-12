"""Drive read-heavy traffic and continuous intake using disposable accounts."""
from datetime import UTC, datetime
import json
import os
from pathlib import Path
from uuid import uuid4

from locust import HttpUser, between, task
from locust.exception import StopUser


class ApiUser(HttpUser):
    abstract = True
    wait_time = between(.4, 1.3)
    email_key = ""

    def on_start(self):
        email = os.environ.get(self.email_key)
        password = os.environ.get("RETRACE_LOAD_PASSWORD")
        if not email or not password:
            raise StopUser("Set RETRACE_LOAD credentials for a disposable stack.")
        with self.client.post("/api/auth/login", json={"email": email, "password": password}, catch_response=True) as res:
            if res.status_code != 200:
                res.failure("Could not authenticate the disposable load-test account.")
                raise StopUser()
            self.client.headers["Authorization"] = "Bearer " + res.json()["token"]


class PassengerTraffic(ApiUser):
    weight = 3
    email_key = "RETRACE_LOAD_PASSENGER"

    @task(4)
    def reports(self):
        self.client.get("/api/reports")

    @task(3)
    def matches(self):
        report = os.environ.get("RETRACE_LOAD_REPORT")
        if report:
            self.client.get(f"/api/reports/{report}/matches", name="/api/reports/:id/matches")
        else:
            self.client.get("/api/stations")

    @task(1)
    def searchable(self):
        report = os.environ.get("RETRACE_LOAD_REPORT")
        if report:
            self.client.post(f"/api/reports/{report}/search", name="/api/reports/:id/search", headers={"Content-Length": "0"})


class OperatorTraffic(ApiUser):
    weight = 1
    wait_time = between(1.5, 3.0)
    email_key = "RETRACE_LOAD_OPERATOR"

    @task(3)
    def inventory(self):
        self.client.get("/api/found")

    @task(1)
    def intake(self):
        path = os.environ.get("RETRACE_LOAD_PHOTO")
        if not path:
            self.client.get("/api/found")
            return
        photo = Path(path)
        payload = {"station": os.environ.get("RETRACE_LOAD_STATION", "MAJ"), "category": "other", "counter": "Load counter",
                   "found_at": datetime.now(UTC).isoformat()}
        category = {"png": "image/png", "jpg": "image/jpeg", "jpeg": "image/jpeg", "webp": "image/webp"}
        with photo.open("rb") as file:
            self.client.post("/api/found", headers={"Idempotency-Key": str(uuid4())},
                             data={"metadata": json.dumps(payload)},
                             files={"photos": (photo.name, file, category[photo.suffix[1:].lower()])})
