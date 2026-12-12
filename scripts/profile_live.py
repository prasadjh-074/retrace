"""Measure loopback API request latency and actual worker completion under concurrent intake."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
import json
import os
from pathlib import Path
from time import perf_counter, sleep
from uuid import uuid4

from prometheus_client.parser import text_string_to_metric_families
import requests

from retrace.benchmark import percentiles, persist


def worker_metrics(url):
    samples = {}
    for family in text_string_to_metric_families(requests.get(url, timeout=5).text):
        if family.name in {"retrace_embedding_seconds", "retrace_vector_search_seconds",
                           "retrace_rerank_seconds", "retrace_match_database_seconds", "retrace_match_total_seconds"}:
            for sample in family.samples:
                if sample.name.endswith(("_sum", "_count")):
                    samples[sample.name] = sample.value
    return samples


def login(base, email):
    response = requests.post(base + "/api/auth/login", timeout=10,
                             json={"email": email, "password": os.environ["RETRACE_LOAD_PASSWORD"]})
    response.raise_for_status()
    return {"Authorization": "Bearer " + response.json()["token"]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", default="http://127.0.0.1:8000")
    parser.add_argument("--worker-metrics", default="http://127.0.0.1:9101/metrics")
    parser.add_argument("--photo", required=True, type=Path)
    parser.add_argument("--description", required=True)
    parser.add_argument("--count", default=6, type=int)
    parser.add_argument("--output", default=Path("experiments/load.json"), type=Path)
    args = parser.parse_args()
    if args.count < 1 or args.count > 20:
        parser.error("Use between one and twenty concurrent test submissions.")
    passenger = login(args.base, os.environ["RETRACE_LOAD_PASSENGER"])
    staff = login(args.base, os.environ["RETRACE_LOAD_OPERATOR"])
    station = os.environ.get("RETRACE_LOAD_STATION", "MAJ")
    media = {"png": "image/png", "jpg": "image/jpeg", "jpeg": "image/jpeg", "webp": "image/webp"}
    before = worker_metrics(args.worker_metrics)
    started = perf_counter()
    report = requests.post(args.base + "/api/reports", headers={**passenger, "Idempotency-Key": str(uuid4())},
                           data={"metadata": json.dumps({"description": args.description})}, timeout=15)
    report.raise_for_status()
    report_id = report.json()["id"]
    photo = args.photo.read_bytes()

    def intake(_: int):
        time0 = perf_counter()
        response = requests.post(args.base + "/api/found", headers={**staff, "Idempotency-Key": str(uuid4())},
            data={"metadata": json.dumps({"station": station, "found_at": datetime.now(UTC).isoformat(), "counter": "Profile"})},
            files={"photos": (args.photo.name, photo, media[args.photo.suffix[1:].lower()])}, timeout=20)
        response.raise_for_status()
        return response.json()["id"], (perf_counter() - time0) * 1000, time0

    with ThreadPoolExecutor(max_workers=args.count) as executor:
        accepted = list(executor.map(intake, range(args.count)))
    recorded = {}
    api_ms = []
    net_ms = []
    first_candidate = None
    path = f"{args.base}/api/reports/{report_id}/matches"
    while perf_counter() - started < 90:
        response = requests.get(args.base + "/api/found", headers=staff, timeout=10)
        response.raise_for_status()
        for row in response.json():
            if row["state"] == "open":
                recorded.setdefault(row["id"], perf_counter())
        request_start = perf_counter()
        response = requests.get(path, headers=passenger, timeout=10)
        elapsed = (perf_counter() - request_start) * 1000
        response.raise_for_status()
        api_ms.append(elapsed)
        if duration := response.headers.get("Server-Timing"):
            net_ms.append(max(0.0, elapsed - float(duration.rsplit("=", 1)[-1])))
        result = response.json()
        if result["candidates"] and first_candidate is None:
            first_candidate = (perf_counter() - started) * 1000
        if all(item_id in recorded for item_id, *_ in accepted) and first_candidate:
            break
        sleep(.2)
    after = worker_metrics(args.worker_metrics)
    stage = {}
    for key in after:
        if not key.endswith("_count"):
            continue
        prefix = key.removesuffix("_count")
        count = after[key] - before.get(key, 0)
        duration = after[prefix + "_sum"] - before.get(prefix + "_sum", 0)
        if count > 0:
            stage[prefix] = {"count": int(count), "mean_ms": duration * 1000 / count}
    end_to_end = [(recorded[item_id] - begun) * 1000 for item_id, _, begun in accepted if item_id in recorded]
    payload = {
        "schema": 1, "dataset": "real photo on an isolated local stack", "parallel_intake_requests": args.count,
        "indexed_items": len(end_to_end), "intake_http_ms": percentiles([elapsed for _, elapsed, _ in accepted]),
        "match_read_http_ms": percentiles(api_ms), "loopback_plus_client_ms": percentiles(net_ms) if net_ms else None,
        "intake_to_visible_indexed_ms": percentiles(end_to_end) if end_to_end else None,
        "first_candidate_visible_ms": first_candidate, "worker_stage_means": stage,
        "visibility_sampling_interval_ms": 200,
    }
    persist(args.output, payload)
    print(json.dumps({"load_report": str(args.output), "indexed": len(end_to_end), "report_id": report_id}))
    if len(end_to_end) != args.count or first_candidate is None:
        raise SystemExit(2)


if __name__ == "__main__":
    main()
