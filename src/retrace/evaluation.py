"""Held-out identity evaluation using actual photographs, plus paired language tests."""
import argparse
from collections import Counter
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from itertools import batched
import json
from math import log2
from pathlib import Path
import random
from time import perf_counter
from typing import Callable
from uuid import NAMESPACE_URL, uuid5

import lightgbm as lgb
import numpy as np
from PIL import Image, ImageDraw, ImageEnhance, ImageFilter
from sklearn.linear_model import LogisticRegression

from .benchmark import persist
from .context import StationGraph
from .encoders import Encoders, MODELS, MT_REV
from .features import Vector, color_names, image_quality, ocr_tokens
from .images import read_photo
from .ranking import (DEFAULT_WEIGHTS, FEATURE_NAMES, THRESHOLDS, baseline, calibration_input,
                      features, probability, row_vector)
from .retrieval import ObjectView
from .vectors import add, flat, hits

MODES = {
    "semantic": {"clip_image", "clip_text"},
    "visual": {"visual"},
    "multimodal": {"clip_image", "clip_text", "visual", "color", "brand", "distinctive", "category", "ocr", "image_quality"},
    "context": set(DEFAULT_WEIGHTS),
}
PERTURBATIONS = ("low light", "rotation", "occlusion", "background", "blur", "compression")
STATION_PATH = ("MYS", "ATT", "MAG", "MAJ", "VID", "CUB", "MGR")
GRAPH = StationGraph([{"from_code": a, "to_code": b, "route_code": "PUR", "minutes": 4}
                     for a, b in zip(STATION_PATH, STATION_PATH[1:])] +
                     [{"from_code": b, "to_code": a, "route_code": "PUR", "minutes": 4}
                      for a, b in zip(STATION_PATH, STATION_PATH[1:])])


@dataclass
class Query:
    identity: str
    present: bool
    hard: bool
    rows: list[tuple[str, dict]]


def dataset_context(record, gallery: bool):
    rng = random.Random(record["id"])
    base = datetime(2026, 4, 1, tzinfo=UTC) + timedelta(minutes=rng.randrange(2 * 24 * 60))
    boarding = rng.randint(0, 4)
    destination = rng.randint(boarding + 1, 6)
    found = rng.randint(boarding, destination) if rng.random() < .8 else rng.randrange(7)
    base_view = {"id": uuid5(NAMESPACE_URL, record["id"]), "category": record["category"]}
    if gallery:
        delay = rng.choice((-65, 16, 30, 60, 90, 240, 720))
        location = STATION_PATH[found]
        return {**base_view, "found_station": location, "custody_station": location,
                "found_at": base + timedelta(minutes=delay)}
    return {**base_view, "lost_at": base, "boarding": STATION_PATH[boarding],
            "destination": STATION_PATH[destination], "direction": STATION_PATH[destination]}


def perturb(image: Image.Image, kind: str) -> Image.Image:
    if kind == "low light":
        return ImageEnhance.Brightness(image).enhance(.40)
    if kind == "rotation":
        return image.rotate(35, Image.Resampling.BILINEAR, expand=True)
    if kind == "occlusion":
        result = image.copy()
        w, h = result.size
        ImageDraw.Draw(result).rectangle((w // 4, h // 3, w * 3 // 4, h * 2 // 3), fill=(65, 65, 65))
        return result
    if kind == "background":
        gray = np.asarray(image.convert("L"))
        mask = Image.fromarray(np.uint8(gray > 25) * 255).filter(ImageFilter.GaussianBlur(.4))
        return Image.composite(image, Image.new("RGB", image.size, "#75666a"), mask)
    if kind == "blur":
        return image.filter(ImageFilter.GaussianBlur(2.4))
    from io import BytesIO

    data = BytesIO()
    image.save(data, "JPEG", quality=12)
    return Image.open(data).convert("RGB")


def image_vectors(encoder, items, *, with_clip: bool = True):
    encoded = {}
    if not items:
        return encoded
    for batch in batched(items, 16):
        keys, images = zip(*batch)
        images = list(images)
        clip = encoder.clip_images(images) if with_clip else [None] * len(images)
        dino = encoder.dino_images(images)
        for key, semantic, visual in zip(keys, clip, dino):
            encoded[key] = [Vector("visual", "image", visual)]
            if semantic is not None:
                encoded[key].append(Vector("semantic", "image", semantic))
    return encoded


def image_attrs(record, images, gallery: bool, ocr: bool):
    values = {"quality": [image_quality(image) for image in images]}
    if gallery:
        words = [(ocr_tokens(image) or []) for image in images] if ocr else []
        values.update({"color": " ".join(record["color"].split()), "brand": record.get("brand", ""),
                       "distinctive": record.get("distinctive", ""), "ocr": " ".join(sorted({w for seq in words for w in seq}))})
    else:
        values["color"] = " ".join(dict.fromkeys(name for image in images for name in color_names(image)))
    return values


class Gallery:
    def __init__(self, records, views):
        self.records = records
        self.views = views
        self.indexes = {space: flat(dim) for space, (_, dim) in MODELS.items()}
        self.owners = {}
        for space, index in self.indexes.items():
            matrix = []
            ids = []
            for record in records:
                key = record["id"]
                for vector in views[key].vectors:
                    if vector.space == space:
                        position = len(self.owners) + 1
                        matrix.append(vector.embedding)
                        ids.append(position)
                        self.owners[position] = key
            if ids:
                add(index, ids, np.stack(matrix))

    def search(self, probes, channels, limit):
        selected = set()
        for vector in probes:
            if (vector.space, vector.channel) not in channels:
                continue
            found = hits(self.indexes[vector.space], vector.embedding, limit * 4)[0]
            selected.update(list(dict.fromkeys(self.owners[vector_id] for vector_id, _ in found))[:limit])
        return selected


def query_rows(records, queries, gallery, variant, limit, *, inject_hard: bool = False):
    by_group = {}
    for record in gallery.records:
        by_group.setdefault(record["group"], set()).add(record["id"])
    channels = {("semantic", "image"), ("semantic", "text"), ("visual", "image")}
    if variant == "semantic":
        channels = {pair for pair in channels if pair[0] == "semantic"}
    elif variant == "visual":
        channels = {("visual", "image")}
    elif variant == "text":
        channels = {("semantic", "text")}
    groups = []
    for key, view in queries:
        record = records[key]
        hard = (by_group.get(record["group"], set()) - {key}) if record.get("hard_family") else set()
        options = gallery.search(view.vectors, channels, limit)
        if inject_hard:
            options |= hard
        groups.append(Query(key, record["present"], bool(hard),
                            [(candidate, features(view, gallery.views[candidate], GRAPH)) for candidate in sorted(options)]))
    return groups


def base_scores(query: Query, mode: str, omit: set | None = None):
    permitted = {"clip_text"} if mode == "text" else MODES[mode]
    weights = {name: DEFAULT_WEIGHTS[name] for name in permitted - (omit or set())}
    return np.asarray([baseline(values, weights)[0] for _, values in query.rows])


def summary(queries, estimator: Callable, confidence=None):
    positions, precisions, errors, rejected, coverage = [], [], [], [], []
    candidates, hard_total = 0, 0
    for query in queries:
        scores = estimator(query)
        order = np.argsort(-scores, kind="stable")
        identities = [query.rows[i][0] for i in order]
        correct = bool(identities and query.present and identities[0] == query.identity)
        score = scores[order[0]] if len(order) else 0.0
        margin = score - scores[order[1]] if len(order) > 1 else 0.0
        score_p = confidence(score, margin, len(order)) if confidence and len(order) else 0.0
        accepted = bool(len(order) and (score_p >= THRESHOLDS["review"] if confidence else score >= .56))
        coverage.append(accepted)
        errors.append(accepted and not correct)
        if not query.present:
            rejected.append(not accepted)
        else:
            found = query.identity in identities
            candidates += found
            positions.append(identities.index(query.identity) + 1 if found else float("inf"))
        hard_total += query.hard
        if confidence:
            precisions.append((score_p, correct))
    total = len(positions)
    metrics = {f"recall_at_{k}": float(np.mean([r <= k for r in positions])) if total else None for k in (1, 5, 10)}
    mrr = float(np.mean([1 / r for r in positions])) if total else None
    metrics.update({
        "queries": len(queries), "gallery_present_queries": total, "hard_queries": hard_total,
        "candidate_recall": candidates / total if total else None, "mrr": mrr, "map": mrr,
        "ndcg_at_10": float(np.mean([1 / log2(1 + r) if r <= 10 else 0 for r in positions])) if total else None,
        "false_match_rate": float(np.mean(errors)) if errors else None,
        "acceptance_rate": float(np.mean(coverage)) if coverage else None,
        "no_match_rejection": float(np.mean(rejected)) if rejected else None,
        "no_match_queries": len(rejected),
    })
    if confidence and precisions:
        metrics.update(calibration_metrics(precisions))
    return metrics


def calibration_metrics(pairs):
    p, y = np.asarray(pairs).T
    bins = []
    ece = 0.0
    for edge in range(10):
        bucket = np.flatnonzero(np.minimum((p * 10).astype(int), 9) == edge)
        if len(bucket):
            predicted, observed = float(p[bucket].mean()), float(y[bucket].mean())
            ece += abs(predicted - observed) * len(bucket) / len(p)
            bins.append({"lower": edge / 10, "mean_prediction": predicted,
                         "observed_fraction": observed, "count": len(bucket)})
    thresholds = []
    for cut in (.25, .45, .65, .80, .90):
        accepted = y[p >= cut]
        thresholds.append({"threshold": cut, "precision": float(accepted.mean()) if len(accepted) else None,
                           "accepted": len(accepted)})
    return {"brier": float(np.mean((p-y) ** 2)), "ece": ece,
            "reliability": bins, "threshold_precision": thresholds}


def fit_ranker(groups, validation, directory: Path):
    train = [q for q in groups if q.present and any(key == q.identity for key, _ in q.rows) and len(q.rows) > 1]
    if len(train) < 6:
        raise ValueError("Too few in-gallery training queries with positives and negatives for LambdaRank.")
    dataset = lgb.Dataset(
        np.asarray([row_vector(values) for query in train for _, values in query.rows]),
        label=[int(key == query.identity) for query in train for key, _ in query.rows],
        group=[len(query.rows) for query in train], feature_name=list(FEATURE_NAMES),
    )
    booster = lgb.train({"objective": "lambdarank", "metric": "ndcg", "num_leaves": 7, "min_data_in_leaf": 8,
                         "learning_rate": .07, "seed": 480, "num_threads": 2, "verbosity": -1,
                         "deterministic": True, "force_col_wise": True}, dataset, num_boost_round=45)

    def predict(query):
        if not query.rows:
            return np.array([])
        return booster.predict(np.asarray([row_vector(values) for _, values in query.rows]), num_threads=1)

    xs, ys = [], []
    for query in validation:
        scores = predict(query)
        ordered = np.argsort(-scores, kind="stable")
        if len(ordered):
            top = ordered[0]
            margin = scores[top] - scores[ordered[1]] if len(ordered) > 1 else 0.0
            xs.append(calibration_input(scores[top], margin, len(ordered)))
            ys.append(int(query.present and query.rows[top][0] == query.identity))
    if len(set(ys)) < 2 or min(Counter(ys).values()) < 2:
        raise ValueError("Validation requires at least two correct and two incorrect top-candidate labels.")
    estimator = LogisticRegression(C=.75, random_state=470).fit(xs, ys)
    calibrator = {"schema": 1, "coef": estimator.coef_[0].tolist(), "intercept": float(estimator.intercept_[0]),
                  "validation_counts": dict(Counter(ys))}
    directory.mkdir(parents=True, exist_ok=True)
    booster.save_model(str(directory / "ranker.txt"))
    persist(directory / "calibration.json", calibrator)
    importance = {name: float(value) for name, value in zip(FEATURE_NAMES, booster.feature_importance("gain"))}
    return predict, lambda score, margin, count: probability(calibrator, score, margin, count), importance


def run(manifest, device, limit, artifact_dir, ocr: bool):
    records = {item["id"]: item for item in manifest["objects"]}
    partition = {split: [item for item in records.values() if item["split"] == split]
                 for split in ("train", "validation", "test")}
    encoder = Encoders(device)
    imgs = {path: read_photo(Path(path)).image for row in records.values()
            for paths in (row["gallery"], row["query"]) for path in paths}
    began = perf_counter()
    encoded = image_vectors(encoder, list(imgs.items()))
    texts = {}
    for batch in batched(list(records.values()), 32):
        for record, vector in zip(batch, encoder.clip_text([record["texts"]["en"] for record in batch])):
            texts[record["id"]] = Vector("semantic", "text", vector)
    print(f"Encoded {len(imgs)} source photographs on {encoder.device}.", flush=True)
    galleries, queries = {}, {}
    for split, items in partition.items():
        gallery_views = {}
        split_queries = []
        for row in items:
            key = row["id"]
            if row["present"]:
                attrs = image_attrs(row, [imgs[path] for path in row["gallery"]], True, ocr)
                gallery_views[key] = ObjectView(dataset_context(row, True), attrs,
                                                [vector for path in row["gallery"] for vector in encoded[path]])
            for path in row["query"]:
                attrs = image_attrs(row, [imgs[path]], False, False)
                split_queries.append((key, ObjectView(dataset_context(row, False), attrs, [*encoded[path], texts[key]])))
        galleries[split] = Gallery([row for row in items if row["present"]], gallery_views)
        queries[split] = split_queries
    top_modes, hard_modes = {}, {}
    for mode in MODES:
        groups = query_rows(records, queries["test"], galleries["test"], mode, limit)
        top_modes[mode] = summary(groups, lambda q: base_scores(q, mode))
        hard_modes[mode] = summary([q for q in groups if q.hard], lambda q: base_scores(q, mode))
    test = query_rows(records, queries["test"], galleries["test"], "context", limit)
    training = query_rows(records, queries["train"], galleries["train"], "context", limit, inject_hard=True)
    validation = query_rows(records, queries["validation"], galleries["validation"], "context", limit)
    failures = []
    importance = {}
    try:
        predictor, calibrated, importance = fit_ranker(training, validation, artifact_dir)
        top_modes["lambdarank_calibrated"] = summary(test, predictor, calibrated)
        hard_modes["lambdarank_calibrated"] = summary([q for q in test if q.hard], predictor, calibrated)
    except ValueError as exc:
        failures.append(str(exc))

    ablations = {name: summary(test, lambda q: base_scores(q, "context", remove)) for name, remove in {
        "route_and_time": {"route", "time"}, "visual_details": {"visual", "detail"},
        "semantic": {"clip_image", "clip_text"},
        "attributes": {"brand", "color", "material", "distinctive", "ocr", "category"},
        "image_quality": {"image_quality"},
    }.items()}

    language, examples = {}, []
    multilingual = [row for row in partition["test"] if row["texts"].get("kn") and row["texts"].get("mixed")]
    for language_key, translate in (("en", False), ("kn", False), ("kn", True), ("mixed", False), ("mixed", True)):
        names = [row["texts"][language_key] for row in multilingual]
        if not names:
            continue
        english = [encoder.translate(name) for name in names] if translate else names
        if translate:
            examples.extend({"language": language_key, "source": source, "translation": rendered}
                            for source, rendered in zip(names, english))
        representations = encoder.clip_text(english, translate=False)
        text_queries = [(row["id"], ObjectView({"id": row["id"]}, {}, [Vector("semantic", "text", embedding)]))
                        for row, embedding in zip(multilingual, representations)]
        groups = query_rows(records, text_queries, galleries["test"], "text", limit)
        language[f"{language_key}_{'translated' if translate else 'original'}"] = summary(
            groups, lambda q: base_scores(q, "text"))
    print("Scored held-out pairs, LambdaRank and language queries.", flush=True)
    base_views = [(row["id"], imgs[row["query"][0]]) for row in partition["test"]]
    robustness = {}
    baseline_queries = [(key, ObjectView({"id": key}, {}, encoded[records[key]["query"][0]])) for key, _ in base_views]
    robustness["held-out angle"] = summary(query_rows(records, baseline_queries, galleries["test"], "visual", limit),
                                          lambda q: base_scores(q, "visual"))
    for kind in PERTURBATIONS:
        enc = image_vectors(encoder, [(key, perturb(image, kind)) for key, image in base_views], with_clip=False)
        perturbed = [(key, ObjectView({"id": key}, {}, vectors)) for key, vectors in enc.items()]
        groups = query_rows(records, perturbed, galleries["test"], "visual", limit)
        robustness[kind] = summary(groups, lambda q: base_scores(q, "visual"))

    return {
        "schema": 1, "kind": "retrieval_quality", "dataset": "COIL-100 controlled real photographs"
        if all(key.startswith("coil-") for key in records) else "identity-labelled real photographs",
        "context": "simulated times and a schematic station graph",
        "generated_at": datetime.now(UTC).isoformat(), "identity_count": len(records), "photo_count": len(imgs),
        "partitions": {name: {"identities": len(rows), "present": sum(row["present"] for row in rows)}
                       for name, rows in partition.items()},
        "split_ids": {name: sorted(row["id"] for row in rows) for name, rows in partition.items()},
        "candidate_limit_per_channel": limit, "device": encoder.device,
        "model_versions": {**MODELS, "translation": MT_REV}, "runtime_seconds": perf_counter() - began,
        "results": top_modes, "hard_negatives": hard_modes, "ablation": ablations,
        "language": language, "translation_examples": examples, "robustness": robustness,
        "feature_importance_gain": importance, "failed_experiments": failures,
        "method": {"ocr": ocr, "capture_conditions": "controlled turntable views for COIL-100", "strong_cutoff": THRESHOLDS["strong"]},
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path)
    parser.add_argument("--device", choices=("auto", "cpu", "mps"), default="auto")
    parser.add_argument("--candidate-k", type=int, default=12)
    parser.add_argument("--output", type=Path, default=Path("experiments/quality.json"))
    parser.add_argument("--artifact-dir", type=Path, default=Path("runtime/rankers/research"))
    parser.add_argument("--ocr", action="store_true")
    args = parser.parse_args()
    if args.candidate_k < 1:
        parser.error("candidate-k must be positive.")
    data = args.manifest.read_bytes()
    report = run(json.loads(data), args.device, args.candidate_k, args.artifact_dir, args.ocr)
    report["manifest_sha256"] = sha256(data).hexdigest()
    persist(args.output, report)


if __name__ == "__main__":
    main()
