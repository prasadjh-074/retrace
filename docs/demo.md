# Demo walkthrough

1. Bring up the native development stack and preload the three checkpoints. Create an operator at station code `MAJ` and a separate admin using the CLI.
2. Create a passenger account and submit a text-only report before the item exists. Use a clear description of a public sample or a photo of an object you own.
3. Sign in as the station operator in a separate browser profile. Register the object with front and side photographs. Review the preview before opting in to sharing. The inventory row transitions from Processing to Available and exposes a printable QR under Inspect.
4. Return to the passenger search. The worker reverse-matches unresolved reports and emits an alert. Inspect the candidate, compare station and date, and submit sample private evidence.
5. At the matching custody station, inspect the private claim evidence, enter a verification note, and approve. Confirm the recipient during physical handover. The report closes and the item leaves search.
6. Sign in as admin and review station inventory, live activity, queue health and benchmark data. The station map is a simulated schematic. The benchmark view labels synthetic vectors and photograph-based evaluation separately.

For an evaluated example, COIL-100 item 76 is a red-orange toy sports car with a yellow stripe. Use its official views as a controlled demo input. Separate capture angles are available using [dataset preparation](../datasets/README.md). Use unrelated look-alikes rather than describing a hypothetical identity as a successful retrieval.

The administration screen below was captured in a disposable browser test after a verified handover.

![Admin operations with live PostgreSQL, Redis and storage status and a simulated station network](images/operations-overview.png)
