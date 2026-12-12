# Photo-assisted ranking and no-match evaluation

RETRACE compared the original weighted policy with a policy that gives text similarity more influence when a photo is present. The updated gate requires at least one candidate with sufficient evidence before showing a list. A second individually eligible look-alike can still remain visible.

## Development data

The public HOPE-Image proxy used 18 registered and six withheld physical toy groceries in separate staged indoor scenes. Each identity contributed one query in English, Kannada, and mixed language per search mode, for 144 trials per policy. Each language used the same query photo for a given identity. The first baseline replay reproduced the saved scores and decisions exactly. Twelve correct items lost first place after a photo was added and remained visible. Photo evidence admitted 12 of 13 leading false suggestions for withheld photo-assisted queries. [HOPE-Image dataset](https://github.com/swtyree/hope-dataset)

| Photo-assisted profile | Rank one | Withheld suggestions | Overall coverage | Registered coverage | Both plausible visible |
| --- | ---: | ---: | ---: | ---: | ---: |
| Original | 17/54 | 13/18 | 64/72 | 51/54 | 9/18 |
| Ranking change | 26/54 | 13/18 | 64/72 | 51/54 | 9/18 |
| Gate change | 16/54 | 12/18 | 61/72 | 49/54 | 9/18 |
| Combined | 25/54 | 12/18 | 61/72 | 49/54 | 9/18 |

In the combined policy, English and mixed photo-assisted rank one each rose from 6/18 to 10/18. Kannada remained at 5/18. Kannada withheld suggestions declined from 4/6 to 3/6, and registered coverage declined from 17/18 to 15/18. Text-only rank one remained 25/54 across all profiles, with 11/18 withheld suggestions. Trials reuse item identities and are paired observations. Generalization to everyday belongings remains unmeasured.

## Reproduce

Prepare a collection using the [manifest protocol](../datasets/field-evaluation/README.md). The runner validates the photos and captures, encodes each input once, and applies all four profiles to the same gallery. Its JSON includes candidate scores, decision reasons, pre-gate and visible ranks, and paired changes.

```sh
. .venv/bin/activate
python -m retrace.field_evaluation /path/to/collection/manifest.csv --validate-only
python -m retrace.field_evaluation /path/to/collection/manifest.csv --compare --output runtime/comparison.json
```

Use the pinned model checkpoints from the setup guide. Set `HF_HUB_OFFLINE=1` once the checkpoints are cached. Use a new output path for every replay.

## Native backpack regression

The registered backpack ranked first for Kannada text, English text, and Kannada with an alternate photo. The unregistered blue backpack returned no reliable match. The native API and worker enforced private evidence access and staff approval before release, then removed the collected item from search. The native integration suite passed 46 tests. The Docker CLI was unavailable for the startup check.
