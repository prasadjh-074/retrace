# PostgreSQL schema

```mermaid
erDiagram
    USERS ||--o{ SESSIONS : authenticates
    USERS ||--o{ ENTRIES : creates
    STATIONS ||--o{ USERS : scopes
    ROUTES ||--o{ ROUTE_EDGES : has
    STATIONS ||--o{ ROUTE_EDGES : connects
    ENTRIES ||--o| FOUND_ITEMS : specializes
    ENTRIES ||--o| LOST_REPORTS : specializes
    STATIONS ||--o{ FOUND_ITEMS : holds
    ENTRIES ||--o{ PHOTOS : includes
    ENTRIES ||--o{ ATTRIBUTES : annotates
    ENTRIES ||--o{ EMBEDDINGS : maps
    ENTRIES ||--o{ VECTOR_CHANGES : revises
    FOUND_ITEMS ||--o{ CANDIDATE_MATCHES : proposed
    LOST_REPORTS ||--o{ CANDIDATE_MATCHES : receives
    CANDIDATE_MATCHES ||--o{ CLAIMS : supports
    CLAIMS ||--o{ OWNERSHIP_EVIDENCE : documents
    FOUND_ITEMS ||--o{ CUSTODY_HISTORY : records
    USERS ||--o{ NOTIFICATIONS : receives
    USERS o|--o{ AUDIT_LOGS : acts
    VECTOR_CLOCK ||..o{ INDEX_SNAPSHOTS : versions
    ENTRIES ||..o{ OUTBOX : schedules
```

`entries` supplies common ownership, lifecycle, idempotency, and expiry data. PostgreSQL checks the discriminator through a composite foreign key. `embeddings.vector_id` maps a FAISS bigint ID to one immutable vector, channel, checkpoint version, and entry. Original and moderated preview keys are independent. `attributes.source` records reported, verified, and inferred values independently.

The registration transaction inserts an entry, subtype, photo references, manually entered attributes, custody history, audit record, and first outbox record. The embedding transaction commits model and vector metadata, visibility, the next journal revision, and downstream event together. The revision counter locks one row until commit. Readers see complete revisions in commit order. A separate exact availability check uses current authoritative inventory before results are presented.

Claim approval and release lock the entry and claim rows. A partial unique index permits a single approved or released claim for an item. Release records the human reviewer and custodian, closes the search report, and journals both removals. Claim records retain stable foreign keys if a rerank supersedes the candidate.

The migrations record checksums and are serialized by a PostgreSQL advisory lock. The data directory mount in Compose follows the versioned PostgreSQL 18 layout. [PostgreSQL container storage documentation](https://github.com/docker-library/docs/blob/master/postgres/content.md)
