"""Benchmark FAISS on generated vectors. Outputs characterize the system workload."""
import argparse
from datetime import UTC, datetime
import json
import os
from pathlib import Path
import platform
from threading import Event, Thread
from time import perf_counter
import subprocess
import sys
from tempfile import TemporaryDirectory

import faiss
import numpy as np
import psutil

from .ann import index_for, read_index, write_index
from .vectors import add, unit


def generate(path: Path, size: int, dim: int, nq: int, seed: int, workload: str):
    rng = np.random.default_rng(seed)
    centers = unit(rng.standard_normal((1024, dim), dtype=np.float32))

    def batch(count):
        noise = rng.standard_normal((count, dim), dtype=np.float32)
        if workload == "clustered":
            noise *= .42 / np.sqrt(dim)
            noise += centers[rng.integers(len(centers), size=count)]
        return unit(noise)

    database = np.lib.format.open_memmap(path / "vectors.npy", mode="w+", dtype="float32", shape=(size, dim))
    for start in range(0, size, 8192):
        database[start:start+8192] = batch(min(8192, size-start))
    database.flush()
    np.save(path / "queries.npy", batch(nq))


def percentiles(delays):
    return {f"p{p}": float(np.percentile(delays, p)) for p in (50, 95, 99)}


def run_one(path: Path, name: str, threads: int, nprobe, ef_search: int, refine_k: int):
    faiss.omp_set_num_threads(threads)
    matrix = np.load(path / "vectors.npy", mmap_mode="r")
    queries = np.load(path / "queries.npy")
    count, dim = matrix.shape
    process = psutil.Process()
    rss0 = process.memory_info().rss
    peak_rss = [rss0]
    stopped = Event()

    def sample_rss():
        while not stopped.wait(.02):
            peak_rss[0] = max(peak_rss[0], process.memory_info().rss)

    sampler = Thread(target=sample_rss, daemon=True)
    sampler.start()
    try:
        start = perf_counter()
        index, parameters = index_for(name, dim, count, nprobe=nprobe, ef_search=ef_search)
        if "fallback" in parameters and name != "flat":
            return {"algorithm": name, "skipped": parameters["fallback"]}
        construction = perf_counter() - start
        train_seconds = 0.0
        if not index.is_trained:
            train_ids = np.random.default_rng(818).choice(count, parameters["training_size"], replace=False)
            training = np.asarray(matrix[train_ids])
            start = perf_counter()
            index.train(training)
            train_seconds = perf_counter() - start
            del training
        start = perf_counter()
        initial = count - min(2000, max(1, count // 10))
        for offset in range(0, initial, 4096):
            stop = min(initial, offset + 4096)
            add(index, np.arange(offset, stop), matrix[offset:stop])
        build = perf_counter() - start
        start = perf_counter()
        add(index, np.arange(initial, count), matrix[initial:])
        append = perf_counter() - start
        rss_after = process.memory_info().rss
        file = path / "benchmark.faiss"
        checksum = write_index(index, file)
        size = file.stat().st_size
        index.search(queries[: min(16, len(queries))], 10)
        timed = []
        obtained = []
        wall = perf_counter()
        for query in queries:
            start = perf_counter()
            _, labels = index.search(query[None, :], 10)
            timed.append((perf_counter() - start) * 1000)
            obtained.append(labels[0])
        throughput = len(queries) / (perf_counter() - wall)
        if name == "flat":
            np.save(path / "exact.npy", obtained)
            recall = 1.0
        else:
            truth = np.load(path / "exact.npy")
            recall = float(np.mean([len(set(row) & set(expected)) / len(expected)
                                    for row, expected in zip(obtained, truth)]))
        refinement = None
        if name == "ivfpq" and refine_k:
            delays = []
            matched = []
            for query, expected in zip(queries, truth):
                start = perf_counter()
                _, shortlist = index.search(query[None, :], min(count, refine_k))
                valid = shortlist[0][shortlist[0] >= 0]
                scores = matrix[valid] @ query
                top = valid[np.argsort(-scores, kind="stable")[:10]]
                delays.append((perf_counter() - start) * 1000)
                matched.append(len(set(top) & set(expected)) / len(expected))
            refinement = {"shortlist": refine_k, "latency_ms": percentiles(delays), "recall_at_10": float(np.mean(matched)),
                          "float_store_bytes": matrix.nbytes, "float_store": "memory-mapped full embeddings"}
        del index
        start = perf_counter()
        recovered = read_index(file, checksum, dim)
        recovery_seconds = perf_counter() - start
        _, first = recovered.search(queries[:1], 10)
        valid_reload = bool(np.array_equal(first[0], obtained[0]))
        return {
            "algorithm": name, "parameters": parameters, "records": count, "dimension": dim,
            "queries": len(queries), "training_seconds": train_seconds,
            "construction_seconds": construction + train_seconds + build + append,
            "insertions_per_second": (count-initial) / max(append, 1e-9), "queries_per_second": throughput,
            "latency_ms": percentiles(timed), "ann_recall_at_10": recall,
            "serialized_bytes": size, "rss_before_bytes": rss0, "rss_after_insertion_bytes": rss_after,
            "process_peak_rss_bytes": max(peak_rss[0], rss_after), "reload_seconds": recovery_seconds,
            "reload_preserved_first_query": valid_reload, "exact_refinement": refinement,
        }
    finally:
        stopped.set()
        sampler.join()


def persist(output: Path, payload: dict):
    output.parent.mkdir(parents=True, exist_ok=True)
    pending = output.with_suffix(".partial")
    pending.write_text(json.dumps(payload, indent=2) + "\n")
    pending.replace(output)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sizes", type=int, nargs="+", default=[10000, 100000])
    parser.add_argument("--algorithms", nargs="+", choices=("flat", "hnsw", "ivfpq"),
                        default=["flat", "hnsw", "ivfpq"])
    parser.add_argument("--dim", type=int, default=512)
    parser.add_argument("--queries", type=int, default=160)
    parser.add_argument("--seed", type=int, default=470)
    parser.add_argument("--threads", type=int, default=4)
    parser.add_argument("--nprobe", type=int)
    parser.add_argument("--ef-search", type=int, default=128)
    parser.add_argument("--refine-k", type=int, default=0, help="Optionally rescore this many IVF-PQ hits against full vectors.")
    parser.add_argument("--workload", choices=("clustered", "iid"), default="clustered")
    parser.add_argument("--work-dir", type=Path)
    parser.add_argument("--output", type=Path, default=Path("experiments/systems.json"))
    parser.add_argument("--child", type=Path, help=argparse.SUPPRESS)
    args = parser.parse_args()
    if min(*args.sizes, args.dim, args.queries, args.threads, args.ef_search, args.nprobe or 1) < 1 or min(args.sizes) < 10:
        parser.error("Use positive parameters and at least 10 database vectors.")
    if args.refine_k and args.refine_k < 10:
        parser.error("Exact refinement needs at least 10 candidates.")
    if args.child:
        print(json.dumps(run_one(args.child, args.algorithms[0], args.threads, args.nprobe,
                                 args.ef_search, args.refine_k)))
        return
    payload = {
        "schema": 1, "kind": "systems", "dataset": "synthetic vectors", "workload": args.workload,
        "seed": args.seed, "threads": args.threads, "created_at": datetime.now(UTC).isoformat(),
        "machine": {"os": platform.platform(), "processor": platform.machine(),
                    "ram_bytes": psutil.virtual_memory().total, "faiss": faiss.__version__},
        "results": [], "complete": False,
    }
    plans = list(dict.fromkeys(["flat", *args.algorithms]))
    env = {**os.environ, "OMP_NUM_THREADS": str(args.threads), "OPENBLAS_NUM_THREADS": str(args.threads)}
    for size in args.sizes:
        with TemporaryDirectory(dir=args.work_dir) as workspace:
            path = Path(workspace)
            generate(path, size, args.dim, args.queries, args.seed, args.workload)
            for name in plans:
                command = [sys.executable, "-m", "retrace.benchmark", "--child", workspace,
                           "--threads", str(args.threads), "--algorithms", name, "--ef-search", str(args.ef_search)]
                if args.refine_k:
                    command += ["--refine-k", str(args.refine_k)]
                if args.nprobe:
                    command += ["--nprobe", str(args.nprobe)]
                result = subprocess.run(command, env=env, check=True, capture_output=True, text=True)
                outcome = json.loads(result.stdout)
                payload["results"].append({"records": size, **outcome})
                persist(args.output, payload)
                print(f"{size:,} vectors · {name} · {outcome.get('latency_ms', outcome.get('skipped'))}", flush=True)
    flat_bytes = {row["records"]: row["serialized_bytes"] for row in payload["results"] if row["algorithm"] == "flat"}
    for row in payload["results"]:
        if "serialized_bytes" in row:
            row["compression_vs_exact"] = flat_bytes[row["records"]] / row["serialized_bytes"]
    payload["complete"] = True
    persist(args.output, payload)


if __name__ == "__main__":
    main()
