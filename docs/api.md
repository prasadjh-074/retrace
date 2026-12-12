# API guide

The development OpenAPI UI is served at `/docs` on the FastAPI port. The frontend proxies `/api` through the same origin. Uploads use multipart form data with a JSON `metadata` field and repeated `photos` parts. New report and found-item requests take a UUID `Idempotency-Key` header. Reuse that UUID after a timeout for the same submission.

| Access | Method and path | Purpose |
|---|---|---|
| Public | `POST /api/auth/register` | Create a passenger account |
| Public | `POST /api/auth/login` | Get an opaque bearer token |
| Public | `GET /api/stations` | Station and route directory with simulation flags |
| Signed in | `GET /api/auth/me`, `POST /api/auth/logout` | Inspect or revoke the current session |
| Passenger | `POST /api/reports`, `GET /api/reports` | Submit or list lost reports |
| Passenger | `GET /api/reports/{id}/matches`, `POST /api/reports/{id}/search` | Poll results or queue a fresh search |
| Passenger | `POST /api/reports/{id}/close` | Close the report and withdraw pending claims |
| Passenger | `POST /api/claims` | Provide private proof for a current candidate |
| Passenger | `GET /api/notifications`, `POST /api/notifications/{id}/read` | View delivered updates |
| Staff | `POST /api/found`, `GET /api/found`, `GET /api/found/{id}` | Intake, list and inspect station inventory |
| Staff | `GET /api/found/{id}/qr`, `POST /api/found/{id}/transfer` | Generate inventory-only QR or record custody transfer |
| Signed in | `GET /api/claims`, `GET /api/photos/{id}/link` | Access role-scoped claims and temporary image links |
| Staff | `GET /api/claims/{id}/evidence`, `GET /api/evidence/{id}` | Inspect retained private proof and signed attachments |
| Staff | `POST /api/claims/{id}/review`, `POST /api/claims/{id}/release` | Document human verification and physical release |
| Admin | `GET /api/ops/overview`, `GET /api/ops/experiments` | Live inventory, audit, system and benchmark aggregates |
| Signed in | `GET /api/events` | Authenticated SSE invalidations and heartbeats |
| Operations | `GET /healthz`, `GET /readyz`, `GET /metrics` | Process, dependencies, and Prometheus metrics |

A text-only report can be submitted with this form. Use current bearer credentials and a new UUID for a new report.

```sh
curl --fail-with-body http://127.0.0.1:8000/api/reports \
  -H "Authorization: Bearer ${RETRACE_SESSION_TOKEN}" \
  -H "Idempotency-Key: $(uuidgen)" \
  -F 'metadata={"description":"ನನ್ನ black backpack ನಲ್ಲಿ ಕೆಂಪು zip ಇದೆ","category":"backpack","boarding":"MAJ","destination":"MGR","direction":"MGR"}'
```

Successful intake returns HTTP 202 and an entry ID. `pending` means the worker has yet to index the entry. `open` means it participates in retrieval. Matching scores are relevance signals. An optional `probability` appears for a calibrated top hit only. Claim approval requires a human verification note and explicit attestation. Authority to hand over the item is checked in a separate transaction.

Photo links expire in two minutes, are bound to the authenticated user, and recheck scope when downloaded. Pass the bearer token when loading the returned relative URL. Role and record violations return 403 or 404. Invalid images return 422, rate windows return 429, and idempotency key mismatches return 409.
