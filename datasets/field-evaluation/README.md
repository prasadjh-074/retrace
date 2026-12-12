# RETRACE field collection kit

Use this kit with 24 distinct physical belongings photographed in everyday conditions. Submit the completed `manifest.csv` and both photo folders together. Include only the belongings and generic surroundings. Leave faces, names, serial numbers, receipts and ownership evidence out of the photos and notes.

For held-out verification, use physical identities that were absent from the HOPE development proxy and the backpack pilot. Finalize the identity labels, sessions, and descriptions before inspecting retrieval results.

## Collect the photos

| Items | Inventory session S1 | Query session S2 | Purpose |
|---|---:|---:|---|
| F01–F18 | 18 photos | 18 photos | Known matches |
| F19–F24 | | 6 photos | Withheld look-alikes |
| **Total** | **18** | **24** | **42 photos** |

- Take inventory photos during one session and query photos in a separate session. Change at least one of angle, lighting, or background. Include realistic clutter where appropriate. Record how each photo was captured in the corresponding conditions cell.
- Assign nearly identical physical items to the three starter pairs. F01 and F02 are P01, F03 and F04 are P02, and F05 and F06 are P03. You can rearrange the labels or add more disjoint pairs. Use descriptions that leave both items plausible when testing a pair, and use the query photo of the actual target.
- Pick a similar registered item for each withheld item and record its ID in `lookalike_of`. Keep those six items out of the inventory folder.
- Name the photos as listed in the manifest. JPEG, PNG, and WebP are supported. Edit the path cell if the name or extension changes. Use single-frame images of at most 8 MiB and 16 megapixels.
- Fill in each item's category, capture conditions, English description, Kannada-script description, and mixed Kannada-English description. Describe the same visible clues in all three. Keep descriptions within 600 characters and use natural search language. Supported categories are `backpack`, `wallet`, `umbrella`, `bottle`, `headphones`, `electronics`, and `other`.

The withheld rows use query photos only. The prefilled IDs and file paths are collection placeholders.

## Validate and run

From the RETRACE repository, using the Python environment in the setup guide:

```sh
python -m retrace.field_evaluation /path/to/collection/manifest.csv --validate-only
python -m retrace.field_evaluation /path/to/collection/manifest.csv --compare --output runtime/field-results.json
```

Use a new output path for each run. The runner uses the current pinned checkpoints, grounded Kannada search, default ranking weights and acceptance policy, and the production image-processing path. It searches a complete isolated gallery of 18 items because the normal candidate limit of 50 exceeds the gallery size. Photo-assisted queries combine the same text with the independent query photo. No station or time clues are supplied for this visual and language evaluation. Input photos remain local. Set `HF_HUB_OFFLINE=1` after the required checkpoints have been cached to run without network access.

`--compare` runs the original baseline, ranking-only change, gate-only change, and current combined policy against identical encoded inputs. The report includes paired changes for registered rank one and withheld suggestions. Use `--profile baseline` to replay only the original baseline.

## Read the report

The JSON includes 144 query trials, raw candidate and score records, collector-supplied capture conditions, and up to one example of each failure type per search mode. For each mode, expect 54 registered-item trials and 18 withheld-item trials. Each language contributes 18 registered and six withheld trials per mode.

- **Rank one** divides the number of registered queries showing the exact item first by all registered queries, including abstentions.
- **False suggestions** divides withheld queries showing one or more candidates by all withheld queries.
- **Coverage** divides queries showing one or more candidates by all queries. Registered coverage applies the same calculation to registered queries.
- **Both visible** divides pair-member queries showing both labeled items by all pair-member queries. This is a visibility measure. A reference photo can legitimately distinguish one member from the other.

Report physical item counts alongside query trial counts. The English, Kannada, and mixed trials share the same identities and are paired observations. Collection identities, near-identity labels, and session conditions are independently recorded by the collector. Keep this field report separate from catalog and fixture checks.
