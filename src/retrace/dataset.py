"""Prepare identity-disjoint manifests from COIL-100 and consented local captures."""
import argparse
from collections import defaultdict
import csv
from hashlib import file_digest
import json
from pathlib import Path
import random
from zipfile import ZipFile

COIL_SOURCE = "https://www1.cs.columbia.edu/CAVE/software/softlib/coil-100.php"
COIL_ARCHIVE = "https://www.cs.columbia.edu/CAVE/databases/SLAM_coil-20_coil-100/coil-100/coil-100.zip"
ROLES = {"gallery", "query"}
COIL_LOOKALIKES = {"rolaids", "sportscar", "tank", "catcan", "firstaid", "ring", "herbcan", "printmug"}


def coil_rows(photos: Path, descriptions: Path, translations: Path):
    with translations.open() as file:
        language = {row["id"]: row for row in csv.DictReader(file)}
    with descriptions.open() as file:
        for row in csv.DictReader(file):
            key = row["id"]
            texts = {"en": row["description"], **{k: v for k, v in language.get(key, {}).items() if k != "id"}}
            yield {
                "id": f"coil-{key}", "category": row["category"], "color": row["color"],
                "group": "coil-" + row["group"], "hard_family": row["group"] in COIL_LOOKALIKES, "texts": texts,
                "source": COIL_SOURCE, "usage": "Public research archive; redistribution terms unspecified",
                "gallery": [str(photos / f"obj{key}__{degree}.png") for degree in (0, 120)],
                "query": [str(photos / f"obj{key}__{degree}.png") for degree in (45, 210)],
            }


def extract_coil(archive_path: Path, target: Path):
    planned = {f"obj{i}__{angle}.png" for i in range(1, 101) for angle in (0, 45, 120, 210)}
    target.mkdir(parents=True, exist_ok=True)
    with ZipFile(archive_path) as archive:
        for row in archive.infolist():
            name = Path(row.filename).name
            if name in planned and row.file_size < 1024 * 1024:
                (target / name).write_bytes(archive.read(row))
                planned.remove(name)
    if planned:
        raise ValueError(f"The archive is missing {len(planned)} selected views.")


def local_rows(csv_path: Path):
    grouped = {}
    with csv_path.open() as file:
        for row in csv.DictReader(file):
            key, role = row["identity"].strip(), row["role"].strip()
            if not key or role not in ROLES or not all(row[k].strip() for k in ("license", "source", "description_en")):
                raise ValueError("Local captures need identity, gallery/query role, source, license and English description.")
            attrs = {"category": row["category"], "color": row.get("color", ""),
                     "brand": row.get("brand", ""), "distinctive": row.get("distinctive", "")}
            provenance = row["source"], row["license"]
            item = grouped.setdefault(key, {
                "id": "local-" + key, "group": "local-" + (row.get("lookalike_group") or key),
                "hard_family": bool(row.get("lookalike_group")),
                **attrs, "source": provenance[0], "usage": provenance[1],
                "texts": {lang: row[f"description_{lang}"] for lang in ("en", "kn", "mixed")
                          if row.get(f"description_{lang}")},
                "gallery": [], "query": [],
            })
            if item["source"] != provenance[0] or item["usage"] != provenance[1]:
                raise ValueError("Use a consistent source/license per local physical identity.")
            item[role].append(str((csv_path.parent / row["path"]).resolve()))
    return list(grouped.values())


def prepare(rows, seed: int = 470):
    rows = list(rows)
    groups = defaultdict(list)
    digests = set()
    ids = set()
    for item in rows:
        if item["id"] in ids:
            raise ValueError(f"Repeated physical identity {item['id']}.")
        ids.add(item["id"])
        groups[item["group"]].append(item)
        for role in sorted(ROLES):
            if not item[role]:
                raise ValueError(f"{item['id']} has no {role} capture.")
            for path in item[role]:
                with Path(path).open("rb") as stream:
                    digest = file_digest(stream, "sha256").hexdigest()
                if digest in digests:
                    raise ValueError(f"Duplicate photo within or across partitions: {path}")
                digests.add(digest)
    rng = random.Random(seed)
    blocks = sorted(groups)
    rng.shuffle(blocks)
    partitions = {"train": [], "validation": [], "test": []}
    # Seed the held-out splits with multiple look-alike families before filling the quotas.
    hard_blocks = [block for block in blocks if len(groups[block]) > 1 and any(row.get("hard_family") for row in groups[block])]
    reserved = {}
    if len(hard_blocks) >= 6:
        for split, selected in (("train", hard_blocks[:2]), ("validation", hard_blocks[2:4]), ("test", hard_blocks[4:6])):
            for block in selected:
                partitions[split].extend(groups[block])
                reserved[block] = split
    targets = {"train": .60 * len(rows), "validation": .20 * len(rows), "test": .20 * len(rows)}
    for block in blocks:
        if block not in reserved:
            split = max(partitions, key=lambda name: targets[name] - len(partitions[name]))
            partitions[split].extend(groups[block])
    for split, items in partitions.items():
        if len(items) < 4:
            raise ValueError(f"The {split} partition needs at least four identities.")
        rng.shuffle(items)
        remaining = {group: len(groups[group]) for group in groups}
        absent = max(1, round(len(items) * .20))
        for item in items:
            item["split"] = split
            family = item["group"]
            can_withhold = not item.get("hard_family") or remaining[family] > 2
            item["present"] = not (can_withhold and absent > 0)
            if not item["present"]:
                remaining[family] -= 1
                absent -= 1
        if all(item["present"] for item in items):
            raise ValueError(f"The {split} partition has no room for a distinct absent-gallery query.")
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--coil-archive", type=Path)
    source.add_argument("--coil-views", type=Path)
    parser.add_argument("--local-manifest", type=Path)
    parser.add_argument("--output", type=Path, default=Path("runtime/quality-dataset.json"))
    parser.add_argument("--labels", type=Path, default=Path("datasets/coil100.csv"))
    parser.add_argument("--translations", type=Path, default=Path("datasets/coil100-kannada.csv"))
    args = parser.parse_args()
    rows = []
    if args.coil_archive or args.coil_views:
        photos = args.coil_views or args.output.parent / "coil-views"
        if args.coil_archive:
            extract_coil(args.coil_archive, photos)
        rows.extend(coil_rows(photos.resolve(), args.labels, args.translations))
    if args.local_manifest:
        rows.extend(local_rows(args.local_manifest))
    if not rows:
        parser.error("Pass an official COIL-100 archive, extracted views, or a local manifest.")
    rows = prepare(rows)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps({"schema": 1, "seed": 470, "objects": rows}, ensure_ascii=False, indent=2))
    print(f"Prepared {len(rows)} physical identities from {sum(len(r['gallery']) + len(r['query']) for r in rows)} photographs.")


if __name__ == "__main__":
    main()
