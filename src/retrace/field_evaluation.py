"""Evaluate a frozen RETRACE configuration against a private field photo collection."""
import argparse
from collections import Counter
import csv
from dataclasses import asdict, dataclass, replace
from datetime import UTC, datetime
from hashlib import sha256
import json
from pathlib import Path
import re
from shutil import which

from PIL import Image

from .contracts import CATEGORIES
from .encoders import CLIP_REV, DINO_REV, MT_REV, Encoders, has_kannada
from .features import FeaturePipeline
from .images import read_photo, sanitize
from .ranking import AcceptancePolicy, Ranker
from .retrieval import ObjectView
from .security import redact

LANGUAGES = ("english", "kannada", "mixed")
MODES = ("text_only", "photo_assisted")
PROFILES = ("baseline", "ranking-only", "gate-only", "current")
FIELDS = (
    "item_id", "status", "category", "ambiguity_pair", "lookalike_of",
    "inventory_photo", "inventory_session", "inventory_conditions",
    "query_photo", "query_session", "query_conditions", *LANGUAGES,
)
LATIN_WORD = re.compile(r"[A-Za-z]{2,}")


@dataclass(frozen=True)
class Capture:
    image: Image.Image
    digest: str
    session: str
    conditions: str

    @property
    def notes(self):
        return {"session": redact(self.session), "conditions": redact(self.conditions),
                "sanitized_sha256": self.digest}


@dataclass(frozen=True)
class FieldItem:
    item_id: str
    status: str
    category: str
    ambiguity_pair: str
    lookalike_of: str
    inventory: Capture | None
    query: Capture
    descriptions: dict[str, str]


def read_manifest(manifest: Path) -> list[FieldItem]:
    """Validate the split, identity labels, capture sessions, and actual photos."""
    root = manifest.resolve().parent
    with manifest.open(encoding="utf-8-sig", newline="") as source:
        reader = csv.DictReader(source)
        if len(reader.fieldnames or ()) != len(FIELDS) or set(reader.fieldnames or ()) != set(FIELDS):
            raise ValueError("Use the field collection manifest with its original column names.")
        rows = []
        for number, raw in enumerate(reader, 2):
            if None in raw or any(value is None for value in raw.values()):
                raise ValueError(f"Row {number} must have one cell per column. Quote text containing commas.")
            rows.append({key: value.strip() for key, value in raw.items()})
    counts = Counter(row["status"] for row in rows)
    if counts != {"registered": 18, "withheld": 6}:
        raise ValueError("The manifest needs exactly 18 registered and 6 withheld rows.")
    ids = [row["item_id"] for row in rows]
    if len(set(ids)) != 24 or any(not re.fullmatch(r"[A-Za-z0-9_-]{1,30}", identity) for identity in ids):
        raise ValueError("Use 24 unique item IDs with letters, numbers, dashes, or underscores.")
    pairs = Counter(row["ambiguity_pair"] for row in rows if row["ambiguity_pair"])
    if len(pairs) < 3 or any(size != 2 for size in pairs.values()):
        raise ValueError("Label at least three nearly identical registered pairs, with two items per pair.")

    registered = {row["item_id"]: row for row in rows if row["status"] == "registered"}
    digests: set[str] = set()

    def capture(row, kind):
        relative = row[f"{kind}_photo"]
        if not relative or not row[f"{kind}_session"] or not row[f"{kind}_conditions"]:
            raise ValueError(f"{row['item_id']} needs a {kind} photo, session, and capture conditions.")
        path = (root / relative).resolve()
        if Path(relative).is_absolute() or not path.is_relative_to(root):
            raise ValueError(f"{row['item_id']} has a {kind} photo path outside the collection folder.")
        if not path.is_file():
            raise ValueError(f"{row['item_id']} is missing its {kind} photo at {relative}.")
        try:
            photo = read_photo(path)
        except (ValueError, OSError) as exc:
            raise ValueError(f"{row['item_id']} has an invalid {kind} photo at {relative}. {exc}") from exc
        if photo.digest in digests:
            raise ValueError(f"{row['item_id']} reuses an existing photo. Capture an independent view.")
        digests.add(photo.digest)
        # The live path encodes JPEG on upload and sanitizes the stored JPEG before inference.
        return Capture(sanitize(photo.jpeg).image, photo.digest,
                       row[f"{kind}_session"], row[f"{kind}_conditions"])

    items = []
    for row in rows:
        identity = row["item_id"]
        if row["category"] not in CATEGORIES:
            raise ValueError(f"{identity} needs a category from the list in the collection guide.")
        group = row["ambiguity_pair"]
        if row["status"] == "withheld":
            if group or any(row[field] for field in ("inventory_photo", "inventory_session", "inventory_conditions")):
                raise ValueError(f"{identity} is withheld. Leave inventory and ambiguity-pair cells empty.")
            if row["lookalike_of"] not in registered:
                raise ValueError(f"{identity} needs a registered look-alike ID.")
        else:
            if row["lookalike_of"]:
                raise ValueError(f"{identity} is registered. Leave its lookalike_of cell empty.")
            if row["inventory_session"].casefold() == row["query_session"].casefold():
                raise ValueError(f"{identity} needs distinct inventory and query sessions.")
            if row["inventory_conditions"].casefold() == row["query_conditions"].casefold():
                raise ValueError(f"{identity} needs different recorded inventory and query capture conditions.")
        descriptions = {lang: redact(row[lang]) for lang in LANGUAGES}
        if any(not 1 <= len(description) <= 600 for description in descriptions.values()):
            raise ValueError(f"{identity} needs all three descriptions, at most 600 characters each.")
        en, kn, mixed = (descriptions[lang] for lang in LANGUAGES)
        if not LATIN_WORD.search(en) or has_kannada(en) or not has_kannada(kn) or LATIN_WORD.search(kn):
            raise ValueError(f"{identity} needs separate English and Kannada-script descriptions.")
        if not has_kannada(mixed) or not LATIN_WORD.search(mixed):
            raise ValueError(f"{identity} needs a mixed description containing Kannada and English.")
        inventory = capture(row, "inventory") if row["status"] == "registered" else None
        items.append(FieldItem(identity, row["status"], row["category"], group,
                               row["lookalike_of"], inventory, capture(row, "query"), descriptions))
    return items


def evaluate(items: list[FieldItem], pipeline: FeaturePipeline, ranker: Ranker) -> list[dict]:
    return evaluate_profiles(items, pipeline, {"current": ranker})["current"]


def evaluate_profiles(items: list[FieldItem], pipeline: FeaturePipeline,
                      rankers: dict[str, Ranker]) -> dict[str, list[dict]]:
    """Encode once and run each policy against the same complete 18-item gallery."""
    gallery = []
    pairs: dict[str, list[str]] = {}
    for item in items:
        if item.inventory is None:
            continue
        encoded = pipeline.encode([item.inventory.image])
        gallery.append(ObjectView({"id": item.item_id, "category": item.category},
                                  encoded.inferred, encoded.vectors))
        if item.ambiguity_pair:
            pairs.setdefault(item.ambiguity_pair, []).append(item.item_id)

    cases = {profile: [] for profile in rankers}
    for item in items:
        photo = pipeline.encode([item.query.image])
        for language, description in item.descriptions.items():
            text = pipeline.encode([], description)
            for mode in MODES:
                # Image attributes and vectors are identical across language variants.
                attrs, vectors = dict(text.inferred), list(text.vectors)
                if mode == "photo_assisted":
                    attrs.update(photo.inferred)
                    vectors.extend(photo.vectors)
                report = ObjectView({"id": f"{item.item_id}-{language}-{mode}", "category": "other",
                                     "description": description}, attrs, vectors)
                relevant = pairs.get(item.ambiguity_pair, [])
                for profile, ranker in rankers.items():
                    ranked = ranker.rank(report, gallery, None)
                    scored = sorted(ranked, key=lambda row: (-row.score, row.item.row["id"]))
                    shown = [row for row in scored if row.state != "no_reliable_match"]
                    visible = [row.item.row["id"] for row in shown]
                    visible_ranks = {identity: index for index, identity in enumerate(visible, 1)}
                    cases[profile].append({
                        "item_id": item.item_id, "status": item.status, "category": item.category,
                        "mode": mode, "language": language, "description": description,
                        "rank": visible_ranks.get(item.item_id),
                        "shown": visible, "relevant_pair": relevant,
                        "both_visible": set(relevant) <= set(visible) if relevant else None,
                        "lookalike_of": item.lookalike_of or None,
                        "query_capture": item.query.notes,
                        "inventory_capture": item.inventory.notes if item.inventory else None,
                        "candidates": [
                            {"item_id": row.item.row["id"], "score": row.score,
                             "state": row.state, "reason": row.decision_reason,
                             "pre_gate_rank": place, "visible_rank": visible_ranks.get(row.item.row["id"]),
                             "evidence": {name: row.values[name] for name in
                                          ("clip_text", "clip_image", "visual", "detail")}}
                            for place, row in enumerate(scored, 1)
                        ],
                    })
    return cases


def counts(cases: list[dict]) -> dict:
    registered = [case for case in cases if case["status"] == "registered"]
    withheld = [case for case in cases if case["status"] == "withheld"]
    ambiguous = [case for case in registered if case["both_visible"] is not None]
    return {
        "rank_one": [sum(case["rank"] == 1 for case in registered), len(registered)],
        "false_suggestions": [sum(bool(case["shown"]) for case in withheld), len(withheld)],
        "coverage": [sum(bool(case["shown"]) for case in cases), len(cases)],
        "registered_coverage": [sum(bool(case["shown"]) for case in registered), len(registered)],
        "both_visible": [sum(case["both_visible"] for case in ambiguous), len(ambiguous)],
    }


def summarize(cases: list[dict]) -> dict:
    by_mode = {}
    for mode in MODES:
        selected = [case for case in cases if case["mode"] == mode]
        by_mode[mode] = {"all": counts(selected), **{
            language: counts([case for case in selected if case["language"] == language])
            for language in LANGUAGES
        }}
    return by_mode


def failure_examples(cases: list[dict]) -> list[dict]:
    examples = []
    for mode in MODES:
        selected = [case for case in cases if case["mode"] == mode]
        checks = (
            ("rank_one_miss", lambda case: case["status"] == "registered" and case["rank"] != 1),
            ("false_suggestion", lambda case: case["status"] == "withheld" and bool(case["shown"])),
            ("pair_member_hidden", lambda case: case["both_visible"] is False),
        )
        for reason, qualifies in checks:
            case = next((case for case in selected if qualifies(case)), None)
            if case:
                examples.append({"failure": reason, **{key: case[key] for key in (
                    "item_id", "language", "mode", "shown", "relevant_pair", "lookalike_of",
                    "query_capture", "inventory_capture",
                )}})
    return examples


def profile_policy(profile: str) -> AcceptancePolicy:
    policy = AcceptancePolicy()
    if profile in {"baseline", "gate-only"}:
        policy = replace(policy, assisted_text_blend=0)
    if profile in {"baseline", "ranking-only"}:
        policy = replace(policy, assisted_image_min=None)
    return policy


def paired_changes(baseline_cases: list[dict], current_cases: list[dict]) -> list[dict]:
    def key(case):
        return case["item_id"], case["mode"], case["language"]

    baseline_by_query = {key(case): case for case in baseline_cases}
    changes = []
    for current in current_cases:
        before = baseline_by_query[key(current)]
        if current["status"] == "registered":
            changed = (before["rank"] == 1) != (current["rank"] == 1)
        else:
            changed = bool(before["shown"]) != bool(current["shown"])
        if changed:
            changes.append({**{name: current[name] for name in ("item_id", "mode", "language", "status")},
                            "before_rank": before["rank"], "after_rank": current["rank"],
                            "before_shown": before["shown"], "after_shown": current["shown"]})
    return changes


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path)
    parser.add_argument("--validate-only", action="store_true")
    parser.add_argument("--output", type=Path, help="New JSON report path")
    parser.add_argument("--device", choices=("auto", "cpu", "mps"), default="auto")
    selection = parser.add_mutually_exclusive_group()
    selection.add_argument("--profile", choices=PROFILES, default="current")
    selection.add_argument("--compare", action="store_true", help="Compare baseline, ablations, and current policy")
    args = parser.parse_args()

    if not args.validate_only and args.output is None:
        parser.error("Supply --output for the field run.")
    if args.output and args.output.exists():
        parser.error("The report path already exists. Use a new path.")
    try:
        items = read_manifest(args.manifest)
    except (OSError, ValueError) as exc:
        parser.exit(2, f"Collection validation failed. {exc}\n")
    print("Validated 18 registered items, 6 withheld items, and 42 distinct photos.", flush=True)
    if args.validate_only:
        return

    encoders = Encoders(args.device, translation_mode="grounded")
    profiles = PROFILES if args.compare else (args.profile,)
    rankers = {profile: Ranker(acceptance=profile_policy(profile)) for profile in profiles}
    pipeline = FeaturePipeline(encoders, visual=True, regions=False, ocr=True)
    cases_by_profile = evaluate_profiles(items, pipeline, rankers)
    ranker = rankers[args.profile]
    cases = cases_by_profile[args.profile]
    report = {
        "evaluation": "held-out physical belongings",
        "capture_provenance": "Collection conditions and physical identities supplied by the collector.",
        "manifest_sha256": sha256(args.manifest.read_bytes()).hexdigest(),
        "configuration": {
            "device": encoders.device, "profile": args.profile, "checkpoints": {"openclip": CLIP_REV, "dinov2": DINO_REV, "marian": MT_REV},
            "translation_mode": "grounded", "weights": ranker.weights, "acceptance": asdict(ranker.acceptance),
            "gallery_size": 18, "requested_candidates": 50, "search": "complete isolated gallery",
            "vision": True, "regions": False, "ocr_executable_available": which("tesseract") is not None,
        },
        "evaluated_at_utc": datetime.now(UTC).isoformat(),
        "capture_conditions": [{"item_id": item.item_id, "status": item.status, "category": item.category,
                                "ambiguity_pair": item.ambiguity_pair or None, "lookalike_of": item.lookalike_of or None,
                                "inventory": item.inventory.notes if item.inventory else None, "query": item.query.notes}
                               for item in items],
        "metrics": summarize(cases), "representative_failures": failure_examples(cases), "cases": cases,
    }
    if args.compare:
        report["comparisons"] = {
            profile: {"acceptance": asdict(rankers[profile].acceptance),
                      "metrics": summarize(other_cases), "cases": other_cases}
            for profile, other_cases in cases_by_profile.items() if profile != args.profile
        }
        report["paired_changes"] = paired_changes(cases_by_profile["baseline"], cases)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("x", encoding="utf-8") as target:
        json.dump(report, target, ensure_ascii=False, indent=2, allow_nan=False)
        target.write("\n")
    print(json.dumps(report["metrics"], indent=2))
    print(f"Saved {args.output}")


if __name__ == "__main__":
    main()
