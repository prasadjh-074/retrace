# Architecture decision records

## ADR 001 — Use independent semantic and visual spaces

**Accepted.** OpenCLIP ViT-B/32 aligns image and text embeddings. DINOv2 ViT-S/14 emphasizes appearance and instance geometry. A 512-dimensional OpenCLIP vector and a 384-dimensional DINOv2 vector have different training objectives and coordinates. Each space has its own FAISS index. Fusion occurs at the scalar feature level. Multiple photos use the average of per-view maximum similarities during reranking. The CLI averages unit vectors in the shared OpenCLIP space and normalizes again.

The deployment uses actual pinned checkpoints. MPS model initialization and inference use CPU fallback when acceleration is unavailable or an operation fails. The OpenCLIP checkpoint uses an English-heavy training corpus. Kannada-script detection sends descriptions through a CPU Marian model that includes Kannada. Romanized Kannada and arbitrary code-switching remain research cases. [OpenCLIP checkpoint](https://huggingface.co/laion/CLIP-ViT-B-32-laion2B-s34B-b79K) · [DINOv2 checkpoint](https://huggingface.co/facebook/dinov2-small) · [Marian checkpoint](https://huggingface.co/Helsinki-NLP/opus-mt-mul-en)

## ADR 002 — Keep PostgreSQL authoritative

**Accepted.** Store immutable float32 vectors in PostgreSQL and materialize read indexes in FAISS. The materialized view can be lost or rebuilt without losing inventory or ownership records. Local main files are checksummed before they are opened. PostgreSQL records the checkpoint, revision, artifact path, and expected count.

The journal serializes revision assignment. A retry cannot overwrite a stable vector mapping for the same entry and model slot. For an operational checkpoint change, assign a new model version, regenerate embeddings, validate a parallel index, then switch readers. During snapshot training a repeatable-read transaction pins a consistent gallery. This can delay vacuum of old row versions. Large deployments should move snapshot building to a suitable isolated read path and monitor PostgreSQL MVCC pressure.

## ADR 003 — Prefer exact search at small scale

**Accepted.** The initial mutable FAISS delta uses stable exact IDs. HNSW offers a high-recall main index at a memory cost. IVF-PQ trains its coarse cells and 8-bit codebooks only with at least 39 examples per centroid. PQ uses independent low-dimensional subspaces to store compact codes. `nprobe` trades search time for more candidate cells. Snapshot compaction publishes a replacement main at a consistent revision. Readers replay the delta and tombstones while holding a process-local lock. [FAISS index selection and training recommendations](https://github.com/facebookresearch/faiss/wiki/Guidelines-to-choose-an-index) · [FAISS implementation FAQ](https://github.com/facebookresearch/faiss/wiki/FAQ)

The raw IVF-PQ shortlist loses neighbors when the true inner products are tightly clustered. A separate benchmark measures exact scoring of 800 shortlist vectors from retained float32 data. The float store remains an explicit storage cost. Default deployments keep a small per-channel candidate limit while this wider read path is profiled with real inventory.

## ADR 004 — Separate ranking from confidence and release authorization

**Accepted.** Weighted scores omit missing features from the denominator. LambdaRank fits candidate groups with known physical-object relevance, including look-alikes. The validation-only logistic model estimates correctness of the top hit from the ranking score, top-two margin, and candidate-count features. When no calibrator is configured, the software emits manual review or abstains. Only a stationed operator or administrator can record approval after evidence review and then record handover.

The bundled experimental ranker is trained on controlled turntable images and simulated context. The weighted baseline is the application default. Enable a learned model through a validated directory with a LightGBM text model and the matching calibrator JSON.

## ADR 005 — Split the API from model inference

**Accepted.** FastAPI handles request validation, sessions, Postgres transactions, and SSE. The worker runs inference and reads Redis consumer groups. A durable SQL outbox bridges the transaction boundary, and Redis provides backpressure, pending jobs, and transport. Redis outage delays jobs while inventory intake can still commit. MinIO stores photographs privately outside transactional rows. Prometheus independently scrapes the API and worker.

The worker is a single leader per database and uses PostgreSQL row locks for idempotency. API instances share sessions in PostgreSQL. Optional SMTP has at-least-once delivery during crashes with stable Message-IDs. Keep SMTP credentials out of artifact manifests. The project uses the Python path while optimizing queue and inference behavior. A Go gateway is deferred until profiling demonstrates a meaningful benefit.

## ADR 006 — Integrate the native OpenMP runtimes in the virtual environment

**Accepted.** The pinned macOS FAISS, PyTorch, and scikit-learn wheels carry distinct OpenMP copies. The tested build aborted once FAISS initialized its runtime and PyTorch loaded another one. The native setup script links the relevant wheels to the PyTorch copy inside the active virtual environment and updates LightGBM’s library reference there. It runs a smoke test after making the change. Linux uses the container build recipe and must be validated independently on the deployment architecture.
