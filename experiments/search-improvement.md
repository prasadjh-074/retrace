# Kannada search and no-match evaluation

The release baseline was replayed through the native API before the revised policy was tested. For Kannada text, Marian omitted the item and translated the zipper detail as “jeeps.” OpenCLIP gave the correct backpack a text cosine of 0.112. Its weighted score of 0.554 fell below the old 0.56 cutoff, leaving no displayed candidates. The unregistered blue backpack exceeded that cutoff with a top score of 0.604 and surfaced both registered items.

The revised retrieval adapter converts recognized Kannada and mixed-language product clues into short English search terms and preserves Latin item and model terms. It uses the existing offline Marian checkpoint when it finds no supported item anchor. The revised decision requires modality-specific retrieval evidence before surfacing a candidate. A clear primary item color can rule out a confidently conflicting verified color or studio-style foreground observation for text-only queries. Ambiguous and missing color information stays permissive. The match ranker still orders candidates and eligible candidates stay subject to manual review.

## Held-out results

Thirty ABO catalog identities were split equally between development and test. Each split had ten gallery SKUs and five absent look-alikes, with one scenario per registered and absent SKU plus five ambiguous pairs. Each scenario was queried in English, Kannada, and mixed language, giving 60 queries per split. The original backpack pilot stayed outside both partitions. The text cosine floor was selected on the development set from a predeclared sweep, prioritizing rank-one retrieval, then fewer false candidates, then retaining both relevant items for manual review where appropriate. The resulting floor was 0.25. Photo floors stayed unchanged from their initial proposed values. The reported evaluation used OpenCLIP on Apple M2 Metal.

| Language | Registered Recall@1, baseline → revised | Absent queries with candidates, baseline → revised | Coverage, baseline → revised |
|---|---:|---:|---:|
| English | 9/10 → 9/10 | 5/5 → 1/5 | 20/20 → 16/20 |
| Kannada | 2/10 → 10/10 | 3/5 → 0/5 | 18/20 → 15/20 |
| Mixed | 8/10 → 9/10 | 5/5 → 0/5 | 20/20 → 14/20 |
| **All** | **19/30 → 28/30** | **13/15 → 1/15** | **58/60 → 45/60** |

Recall@1 is based on the first item shown to the passenger, with abstentions counted as misses. Coverage is the fraction of all queries with at least one visible candidate. With the grounded adapter and the old gate, Kannada Recall@1 was 8/10, but all 15 absent queries returned candidates. This separates the improvement from query adaptation and the change in what the gate allows through.

Median query preparation time for Kannada was 332 ms with Marian versus 0.12 ms with the scoped adapter. For mixed queries it was 351 ms versus 0.05 ms. This timing excludes OpenCLIP and API work. The test descriptions largely contain terms supported by the local dictionary. A broader Kannada vocabulary and unrelated, conversational queries will exercise the fallback more often.

## Original pilot replay

| Case | Frozen release | Revised deployment |
|---|---|---|
| Kannada text only | No reliable match | Correct item ranked first, manual review |
| English control | Correct item ranked first | Correct item ranked first |
| Kannada plus separate photo | Correct item ranked first | Correct item ranked first |
| Absent blue backpack | Two candidates | No reliable match |

The native FastAPI, PostgreSQL, Redis, MinIO, and real-model replay verified that the passenger could submit a claim, only staff could inspect the private evidence, release before approval was blocked, approval and release succeeded, and the collected item was removed even from a separate open search. All 39 Python tests passed against disposable native services. Docker was unavailable, so Compose startup remains unverified.

## Remaining errors and limits

One absent umbrella query in English still surfaced a candidate for manual review. The same registered electronic accessory was ranked second for its English and mixed descriptions. Both relevant candidates stayed visible for 11/15 ambiguous cases, down from 15/15. The release remains human-authorized. These are small, paired catalog experiments across controlled views, so the operating point needs validation on local lost-property photographs. The optional learned ranker retains its own calibration path.

Existing reports refresh their stored text embeddings on their next queued forward search. Verified gallery colors still work with previously indexed photos. The foreground clue is populated on photo ingestion and limited to conclusive studio-style images.

[Held-out records and development sweep](search-validation.json) · [Baseline pilot](pilot-baseline.json) · [Revised pilot](pilot-revised.json) · [Dataset provenance](../datasets/search-validation/README.md)

With the configured checkpoints already cached:

```sh
python scripts/evaluate_search.py --output experiments/search-validation.json --policy-output runtime/search-policy.json
```

Create `runtime/` first if needed. The worker defaults to the reported policy. Set `RETRACE_ACCEPTANCE_POLICY_PATH` to load a separately validated JSON policy and `RETRACE_TRANSLATION_MODE=marian` to compare translation behavior.
