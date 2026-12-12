# Threat model

## Assets and boundaries

The primary assets are private passenger evidence, unmoderated photographs, session tokens, identity labels, custody authority, and the ability to locate property. Trust boundaries exist between the browser, API, Postgres, private object storage, Redis, worker, and separate experimental model artifacts.

| Threat | Control | Remaining exposure |
|---|---|---|
| Passenger enumerates another report or claim | Ownership checks, random entry IDs, scoped queries, authenticated private links | Category and approximate station are intentionally shared with the owner of an active report that matched |
| Station employee opens evidence from another station | API checks current custody, including when each attachment is requested | Network administrators have cross-station authority and access must be governed |
| Session theft or credential guessing | Argon2id, random opaque bearer tokens stored as digests, expiration and revocation, IP and account rate windows, TLS at the ingress | Stolen bearer tokens work until revoked or expired. Local development uses loopback HTTP |
| Oversized, malformed, or metadata-rich photo | HTTP body bound, per-photo cap, dimension cap, format allowlist, JPEG re-encoding, EXIF removal, MIME served by app | Image and OCR libraries still parse untrusted content. Run with constrained resources and keep dependencies patched |
| Evidence or identifiers appear in results | Evidence lives in a separate table and media prefix. Candidate previews require human moderation and have lower resolution. Public result fields exclude OCR, private descriptions, and receipt images | Manually moderated photos can contain readable information. Automatic redaction covers common email and phone patterns in text. It does not detect all PII in pixels or multilingual text |
| Race between claims or unauthorized handover | Row locks, unique active approval, explicit human verification and release endpoints, custody events and audits | Staff collusion and physically bypassed handover require organizational controls |
| Deliberate similar item or duplicate photo | pHash and sanitized digest, modality and route cues, grouped ranking, calibration and abstention, human review | An identical mass-produced object can remain indistinguishable without hidden evidence |
| Spoofed queue messages or replay | Worker resolves transport IDs against a locked durable outbox row. State and event keys make processing idempotent | A compromised Redis host can delay work and expose event timings. Isolate Redis and authorize transport in production |
| Tampered checkpoints, index files, or rankers | Version-pinned upstream checkpoints, safetensors for vision, hash-checked trusted FAISS snapshots, filesystem isolation | Marian uses the pinned PyTorch archive with the framework’s restricted loader. Treat custom weights and learned artifacts as privileged deployment inputs |
| Data retained after purpose expires | Configured evidence and inventory expiry, session cleanup, outbox-backed object pruning, reviewable orphan sweep | Database backups and bucket version history need their own retention and encryption policy |
| Database administrator or host compromise | MinIO private bucket, application role scoping, redacted operational logs, restricted network | Evidence text lives in Postgres. Encrypted volumes and backup access controls are part of the deployment boundary |

There is no facial recognition, biometric feature extraction, or passenger surveillance. Uploaders should crop to the item and keep bystanders and personal documents outside inventory shots. Access to real private evidence requires explicit staffing authorization.

## Deployment security

Use TLS for browser and backend transport, separate DB migration and application roles, a bucket-scoped MinIO account, authenticated Redis, encrypted volumes and backups, and a restricted metrics network. Compose provides a loopback development configuration. Set the proxy trust boundary to the actual ingress addresses for forwarded IP rate limiting. Never expose administrative metrics or the object-store control plane on the public ingress.

Audit rows contain action and record/station IDs. Sensitive text, object contents, credentials, and signed URL query strings stay out of access logs in the deployment recipe. On staff offboarding, disable the user and revoke sessions. On a suspected host breach, rotate credentials and the signing key and invalidate sessions.

The integration suite exercises role checks, forged access through cross-user links, private evidence, invalid uploads, explicit approval and handover, and safe handling of duplicate input. See the measured run record in [Experiments](../experiments/README.md).
