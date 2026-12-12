# System design and operations

## Local deployment

From the repository root, use Python 3.12, Node.js 22+, Docker Compose, and local Tesseract if OCR is enabled. The setup script installs a virtual environment and creates a permission-restricted `.env` with randomized secrets. The app starts without a learned model. Warm the checkpoints once while online and set a persistent `HF_HOME`. All inference then runs locally.

```sh
./scripts/setup-native.sh
. .venv/bin/activate
docker compose up -d --build postgres redis minio
retrace migrate
retrace storage-init
retrace models --device auto
retrace user-add --role operator --station MAJ --email station@example.test --name 'Station desk'
retrace user-add --role admin --email admin@example.test --name 'Network administrator'
```

Run these services in separate terminals from the repository root. Passenger accounts self-register in the portal.

```sh
. .venv/bin/activate
uvicorn retrace.api:create_app --factory --port 8000 --no-access-log
```

```sh
. .venv/bin/activate
retrace worker
```

```sh
cd frontend
npm ci
npm run dev
```

Open `http://127.0.0.1:5173` for native development. Native Python exposes Apple Metal on supported macOS hardware. `RETRACE_DEVICE=cpu` enforces CPU inference. The pinned macOS FAISS wheel targets macOS 14+ on Apple Silicon. Run the shared OpenMP setup after reinstalling the binary packages. Tesseract defaults to English OCR for visible brand and label tokens. Set `RETRACE_OCR_ENABLED=false` when it is unavailable or during performance isolation.

## Containerized API and worker

The `app` profile builds the CPU Python image, provisions the private bucket and schema, and serves React through Nginx. The MinIO image builds the pinned upstream security release from source. Core infrastructure defaults to loopback host ports. Use only one API/worker mode at a time when the host ports overlap.

```sh
docker compose --profile app --profile observability up -d --build
docker compose --profile app run --rm api retrace user-add --role admin --email admin@example.test --name Admin
docker compose --profile app run --rm api retrace models --device cpu
```

Open the containerized portal at `http://127.0.0.1:8080`. Grafana runs at `http://127.0.0.1:3000` when enabled. Credentials and URLs are configured by `.env`. For native worker/API metrics from Compose on macOS, use `docker compose -f compose.yaml -f compose.native-observability.yaml --profile observability up -d` and ensure the VM can reach ports 8000 and 9101 on the host. All service-to-service routes and the optional SMTP integration are described in [API](api.md) and [Threat model](threat-model.md).

## Workflow and consistency

```mermaid
sequenceDiagram
    participant A as FastAPI
    participant P as PostgreSQL
    participant R as Redis
    participant W as Worker
    A->>P: Commit inventory and registration event
    W->>P: Lease publishable outbox rows
    W->>R: Publish durable event IDs
    R-->>W: Read or reclaim a pending ID
    W->>P: Lock event and persist effects
    W->>P: Commit finished marker and next outbox event
    W->>R: Acknowledge
    Note over P,W: Embedding, index refresh, reverse matching, notification
```

Files are stored under opaque keys. A failed or interrupted transaction can leave a blob without a DB reference. The orphan sweep checks references again after a grace day, and `sweep-orphans --apply` queues deletion. The worker runs retention batches every minute. `retrace expire` runs one batch immediately. Keep backup versions and storage retention aligned with the documented policy.

Outbox retry starts after two seconds and backs off exponentially, with five failed attempts leading to a dead letter. Redis Streams carry only durable job IDs. The database remains the record for retries and dead events. An operator can correct a dependency and run `retrace retry EVENT_ID` to reset that job. Worker termination before acknowledgment is recovered through `XAUTOCLAIM`. At-least-once semantics apply to optional SMTP with a stable Message-ID. Durable in-app notification state is the default.

## Index operations

- Use `retrace compact --algorithm ivfpq` to snapshot four namespaces. Undertrained partitions fall back to Flat. Take an HNSW snapshot for high-recall low-latency deployments with sufficient memory.
- Use `retrace reconcile` to replay the authoritative entry state after an operational inconsistency. Readers detect journal gaps and do a bounded-cursor rebuild.
- Snapshot publication is observed on subsequent searches. Keep snapshot storage private. If a file is invalid, readers try older matching versions and can rebuild from PostgreSQL.
- The delta is exact and current. For an optional exact shortlist refinement against PostgreSQL, set `RETRACE_MAIN_REFINE_K` and tune `retrace compact --nprobe N`. The synthetic refinement benchmark uses memory-mapped floats and measures a different I/O path. As resident memory, delta size, or tombstones grow, compact. Preserve PostgreSQL backups for the source of truth. Snapshot files are derived data.

## Deployment decisions and limits

Compose runs a single-node development stack. For field deployment, define station role provisioning and revocation, DB/object-store backup and tested restores, encrypted ingress and transport, appropriate volume capacity, local privacy procedures, and trusted data sources. More than one worker per database needs a partitioning and fencing design. A changing service topology requires separately measured latency and concurrency. Optional Go gateway work is deferred pending profiling.
