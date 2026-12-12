# Architecture

RETRACE tracks lost property across station inventories. It treats a retrieved candidate as a lead for a human custody workflow.

```mermaid
flowchart LR
    P[Passenger] --> UI[React portals]
    O[Station staff] --> UI
    A[Administrator] --> UI
    UI -->|HTTPS, scoped bearer session, SSE| API[FastAPI]
    API --> DB[(PostgreSQL)]
    API --> S3[(Private MinIO)]
    API --> IDX[FAISS readers]
    DB --> OB[Outbox relay]
    OB --> R[(Redis Streams)]
    R --> W[Inference and matching worker]
    W --> S3
    W --> DB
    W --> IDX
    DB -->|vector change journal| IDX
    DB --> C[Compaction command]
    C --> S[(Versioned snapshots)]
    S --> IDX
    API --> M[Prometheus and Grafana]
    W --> DB
```

## System invariants

- PostgreSQL owns inventory availability, role scope, claim state, vector IDs, and event delivery state.
- OpenCLIP provides a unit-normalized shared image and text space. DINOv2 provides a separate unit-normalized image space. Cosine similarity is the inner product of unit vectors within one space.
- Candidates are checked against current custody before delivery. Route and time contribute features under uncertainty.
- A transactional event journal and a serialized vector change journal let consumers and readers recover independently.
- Staff must review private evidence and authorize physical release. Model decisions affect search presentation.
- Product usage runs against local models. The separate systems benchmark uses generated vectors with explicit provenance.

See [design and operations](operations.md), [decisions](decisions.md), [schema](schema.md), and [threat model](threat-model.md).
