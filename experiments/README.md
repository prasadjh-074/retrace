# Measured experiments

Runs were executed on one Apple M2 MacBook Air with 16 GB of unified memory. The native runtime used Python 3.12.14, PyTorch 2.9.1 and FAISS CPU 1.12.0. The latest evaluation artifacts are checked into this directory. The Apple Silicon OpenMP linkage issue was reproduced and corrected inside the project virtual environment before measuring inference.

## Controlled real-photo retrieval

The evaluation uses 100 COIL-100 physical objects and 400 source photographs. Train, validation, and test contain 62, 19, and 19 disjoint identities. Two angles per identity are available to the gallery for gallery-present identities. Two different angles per identity are used for queries. Test contains 38 queries, 30 with a gallery counterpart and eight without. The reported hard subset contains 24 queries from visually similar product families, with 20 gallery-present queries. Two images of one physical object share statistical dependence.

| Ranker | Recall@1 | Recall@5 | Recall@10 | nDCG@10 | No-match rejection |
|---|---:|---:|---:|---:|---:|
| OpenCLIP semantic | 100% | 100% | 100% | 1.000 | 0% |
| DINOv2 visual | 100% | 100% | 100% | 1.000 | 0% |
| Multimodal | 100% | 100% | 100% | 1.000 | 0% |
| Weighted with route and time | 100% | 100% | 100% | 1.000 | 0% |
| LambdaRank + validation calibration | 100% | 100% | 100% | 1.000 | 100% |

All rankers reached the same within-gallery ordering scores on this split. MRR and mAP were 1.000 with one relevant identity per query. Baseline scores accepted all eight absent-gallery queries at the prototype threshold, for a 21.1% false-match rate across all 38 test queries. The calibrated model rejected all eight and accepted all 30 correct top hits at the 0.45 review threshold. Brier score was 0.0013 and ten-bin ECE was 0.0137. These are small-sample outcomes. The visual setting is controlled, context is simulated and correlated with identity, and station inventory can contain near-identical items under very different capture conditions. The research weights are excluded from default deployment. [Raw quality metrics and feature data](quality.json) · [Reliability figure](quality-reliability.png)

The paired text-only comparison has 12 queries and nine gallery-present identities. Recall@1 was 100% for English, 0% for raw Kannada and 22.2% after Kannada translation. Mixed-language queries reached 44.4% before translation and 55.6% after it. Translation did not close the English performance gap. Example translations are in the raw report. DINOv2 reached 15/15 on a held-out angle and 14/15 with blur or heavy JPEG compression in the perturbation study. Rotation, low light, occlusion, and replacement-background perturbations each reached 15/15 under this controlled setup. Field camera, lighting, background, and look-alike coverage remain unmeasured.

The weighted ablations and feature gains are recorded in the JSON. The ceiling in this test split prevents a defensible estimate of small feature gains. Precision thresholds and no-match behavior should be re-estimated on transit-specific capture sessions. [Dataset protocol](../datasets/README.md)

## FAISS systems benchmarks

512-dimensional normalized vectors, 100 independent queries at each size, four FAISS threads, clustered synthetic workload, fixed seeds, and separate processes per algorithm. Exact FAISS Flat supplies the ANN ground truth. Timings are warm single-query CPU search. Construction includes training and insertion. The approximate search runs cover 10,000, 100,000 and 1,000,000 vectors.

| 1M-vector configuration | ANN Recall@10 | p95 | Serialized compression vs Flat |
|---|---:|---:|---:|
| Flat | 100% | 46.90 ms | 1.0× |
| HNSW | 98.1% | 0.47 ms | 0.9× |
| IVF-PQ raw | 10.2% | 1.57 ms | 27.6× |
| IVF-PQ plus exact scoring of 800 candidates | 98.2% | 2.48 ms | 27.6× for the main index |

Raw PQ codes do a poor job of ordering tightly clustered neighbors. The tuning run increased `nprobe` to 100 and used exact inner products on an 800-vector shortlist. The refinement measurement requires an additional 1.91 GiB float store and includes memory-map access. It does not measure the PostgreSQL refinement path. The reported serialized compression applies to the FAISS main, and the JSON keeps process RSS and sizes separate. Use the HNSW configuration where all vectors can remain resident, or validate the broader compressed shortlist against real inventory and storage latency. [10k and 100k runs](systems.json) · [1M run](systems-million.json) · [Refinement run](systems-refined.json) · [Latency and recall figure](faiss-latency-recall.png)

```sh
python -m retrace.benchmark --sizes 10000 100000 --queries 100 --threads 4
python -m retrace.benchmark --sizes 1000000 --queries 100 --threads 4 --output experiments/systems-million.json
python -m retrace.benchmark --sizes 1000000 --algorithms ivfpq --queries 100 --threads 4 --nprobe 100 --refine-k 800 --output experiments/systems-refined.json
```

## Local end-to-end, load, and recovery

- The native OpenCLIP smoke test retrieved the correct COIL-100 identity at rank one from eight gallery images for a distinct-angle photo plus text on MPS. On CPU, OpenCLIP returned 512 dimensions, DINOv2 returned 384, and the local translator returned English for both Kannada and mixed Kannada-English smoke inputs.
- Six concurrent uploads all became searchable. p95 intake HTTP was 36 ms and p95 time to visible indexed state was 1.26 s. First candidate visibility was 1.32 s after initial submission. The observer sampled every 200 ms. Match-read p95 was 4.61 ms and the loopback plus client overhead estimate was 1.78 ms p95. Worker mean timings were 117.22 ms for inference, 0.05 ms for FAISS search, 0.17 ms for ranking and 0.67 ms for candidate DB reads in this small-gallery run.
- Locust ran six authenticated clients with concurrent read, search and intake traffic. There were 124 requests, zero failures and 22 ms aggregate HTTP p95, including login. This is a smoke load on a warmed local stack.
- A disposable Redis consumer was killed after stream delivery and before PostgreSQL commit. The event became delivered in 15.16 s, consistent with the configured 15 s idle reclaim. The pending group count returned to zero. Corrupt snapshot fallback and exact rebuild were verified separately in the integration tests.
- The 19-test Python suite passed against isolated native PostgreSQL, Redis, and the patched MinIO source build. The two Playwright tests passed in Chrome against real models and API. They covered text-only reporting, future reverse matching, a private claim, authenticated human approval and release, mobile layout, and live benchmark data. TypeScript and the Vite production build passed.
- The deployment YAML passed the upstream Compose schema, and the pinned registry tags resolved. This Mac had no Docker daemon for booting the Linux containers. SMTP delivery failure was injected in integration testing. External email delivery, Grafana rendering in Docker, and field data collection remain unverified.

[Live timings](load.json) · [Locust results](locust-stats.csv) · [Crash drill](recovery.json)

For another disposable deployment, supply `RETRACE_LOAD_PASSENGER`, `RETRACE_LOAD_OPERATOR`, `RETRACE_LOAD_PASSWORD`, `RETRACE_LOAD_PHOTO`, and an owned indexed `RETRACE_LOAD_REPORT` to Locust. The profiling script can create that report and check indexing under concurrent uploads.

```sh
python scripts/profile_live.py --photo runtime/reference.jpg --description 'A red backpack with a white zipper'
locust -f tests/locustfile.py --headless --host http://127.0.0.1:8000 --users 6 --spawn-rate 4 --run-time 24s
python scripts/measure_recovery.py --test-recipient load-passenger@example.test
```

For browser verification, set `RETRACE_E2E_URL`, `RETRACE_E2E_OPERATOR`, `RETRACE_E2E_ADMIN`, `RETRACE_E2E_PASSWORD`, and `RETRACE_E2E_PHOTO`. Use an empty test inventory and a photo of the orange toy car from the COIL license/source workflow. Install the Playwright browser with `npx playwright install chromium` in `frontend`, or set `RETRACE_E2E_CHANNEL=chrome` to use an installed Chrome. Run `npm run test:e2e`.

See [Kannada search and no-match evaluation](search-improvement.md) for the newer held-out catalog benchmark and replay of the backpack pilot.
