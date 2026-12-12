"""Paired offline search evaluation. Fit the gate on development SKUs only."""
import argparse
import csv
from dataclasses import asdict
from hashlib import sha256
import json
from pathlib import Path
from statistics import median
from time import perf_counter

from retrace.appearance import description_color, foreground_colors
from retrace.encoders import Encoders
from retrace.features import Vector, image_quality
from retrace.images import sanitize
from retrace.ranking import AcceptancePolicy, Ranker
from retrace.retrieval import ObjectView

LANGUAGES = ("english", "kannada", "mixed")
PILOT = {"B08DTNNRPH", "B084CFV42P", "B07TPYLKQ6"}


def read_rows(path):
    with path.open(encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle))


def evaluate(samples, galleries, policy=None):
    ranker = Ranker(acceptance=policy)
    cases = []
    for label, language, normalized, view in samples:
        ranked = ranker.rank(view, galleries[label["split"]], None)
        visible = [row for row in ranked if row.state != "no_reliable_match"]
        expected = label["relevant_skus"].split()
        cases.append({
            "query_id": label["query_id"], "language": language, "kind": label["kind"],
            "text": label[language], "encoded_text": normalized, "expected_skus": expected,
            "shown": [row.item.row["id"] for row in visible],
            "rank_one": bool(visible and visible[0].item.row["id"] in expected),
            "candidates": [{"sku": row.item.row["id"], "cosine": row.values["clip_text"],
                            "score": row.score, "decision": row.state, "reason": row.decision_reason}
                           for row in ranked],
        })
    return cases


def metrics(cases):
    present = [row for row in cases if row["kind"] == "registered"]
    absent = [row for row in cases if row["kind"] == "absent"]
    ambiguous = [row for row in cases if row["kind"] == "ambiguous"]
    return {"queries": len(cases),
            "recall_at_1": [sum(row["rank_one"] for row in present), len(present)],
            "false_candidates": [sum(bool(row["shown"]) for row in absent), len(absent)],
            "coverage": [sum(bool(row["shown"]) for row in cases), len(cases)],
            "ambiguous_both_shown": [sum(set(row["expected_skus"]) <= set(row["shown"]) for row in ambiguous),
                                     len(ambiguous)]}


def select_policy(samples, galleries):
    trials = []
    # Prefer preserved registered-item recall, then fewer absent hits, then retaining
    # ambiguity for review. Prefer the less restrictive floor when metrics tie.
    for floor in (.16, .18, .20, .21, .22, .23, .24, .25, .26, .28, .30):
        for margin in (0., .015, .025):
            policy = AcceptancePolicy(text_min=floor, text_margin=margin)
            counts = metrics(evaluate(samples, galleries, policy))
            key = (counts["recall_at_1"][0], -counts["false_candidates"][0],
                   counts["ambiguous_both_shown"][0], -floor, -margin)
            trials.append((key, policy, counts))
    _, selected, _ = max(trials, key=lambda row: row[0])
    return selected, [{"policy": asdict(policy), "counts": counts} for _, policy, counts in trials]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--device", choices=("auto", "cpu", "mps"), default="auto")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--policy-output", type=Path, required=True)
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1] / "datasets"
    catalog_file = root / "search-validation/catalog.csv"
    queries_file = root / "search-validation/queries.csv"
    catalog, labels = read_rows(catalog_file), read_rows(queries_file)
    splits = ("development", "test")
    groups = {split: {row["sku"] for row in catalog if row["split"] == split} for split in splits}
    if any(not group or group & PILOT for group in groups.values()) or groups["development"] & groups["test"]:
        raise ValueError("Expected disjoint SKU partitions outside the backpack pilot.")
    for row in labels:
        group = groups[row["split"]]
        ids = set(row["relevant_skus"].split()) | ({row["reference_sku"]} if row["reference_sku"] else set())
        if not ids <= group or not ids:
            raise ValueError(f"Invalid SKU partition for {row['query_id']}.")

    models = Encoders(args.device)
    galleries = {split: [] for split in splits}
    for split in splits:
        gallery = [row for row in catalog if row["split"] == split and row["registered"] == "true"]
        images = []
        for row in gallery:
            blob = (root / row["photo"]).read_bytes()
            if sha256(blob).hexdigest() != row["sha256"]:
                raise ValueError(f"Checksum mismatch for {row['sku']}.")
            images.append(sanitize(sanitize(blob).jpeg).image)
        vectors = models.clip_images(images)
        for row, image, vector in zip(gallery, images, vectors):
            galleries[split].append(ObjectView({"id": row["sku"], "category": row["category"]},
                {"quality": [image_quality(image)], "foreground_colors": foreground_colors([image])},
                [Vector("semantic", "image", vector)]))

    def samples(split, mode):
        rows, timings = [], {lang: [] for lang in LANGUAGES if lang != "english"}
        for row in labels:
            if row["split"] != split:
                continue
            for language in LANGUAGES:
                start = perf_counter()
                normalized = models.translate(row[language], mode=mode)
                if language in timings:
                    timings[language].append((perf_counter() - start) * 1000)
                rows.append((row, language, normalized))
        views = []
        for start in range(0, len(rows), 16):
            chunk = rows[start:start + 16]
            vectors = models.clip_text([item[2] for item in chunk], translate=False)
            for (label, language, normalized), vector in zip(chunk, vectors):
                color = description_color(normalized) if mode == "grounded" else None
                views.append((label, language, normalized, ObjectView(
                    {"id": label["query_id"], "description": label[language]},
                    {"query_color": color} if color else {}, [Vector("semantic", "text", vector)],
                )))
        return views, {lang: median(times) for lang, times in timings.items()}

    dev, _ = samples("development", "grounded")
    policy, trials = select_policy(dev, galleries)
    args.policy_output.write_text(json.dumps(asdict(policy), indent=2) + "\n")
    print(f"Locked development policy {policy}", flush=True)
    result = {"device": models.device, "gallery_sizes": {key: len(value) for key, value in galleries.items()},
              "identities": {split: sorted(ids) for split, ids in groups.items()}, "policy": asdict(policy),
              "dev_trials": trials, "held_out": {}}
    for name, mode, active in (("baseline", "marian", None),
                               ("grounded_legacy_gate", "grounded", None),
                               ("revised", "grounded", policy)):
        rows, timings = samples("test", mode)
        cases = evaluate(rows, galleries, active)
        counts = {"all": metrics(cases), **{lang: metrics([row for row in cases if row["language"] == lang])
                                            for lang in LANGUAGES}}
        result["held_out"][name] = {"counts": counts, "translation_median_ms": timings, "cases": cases}
        print(name, counts, flush=True)
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n")


if __name__ == "__main__":
    main()
