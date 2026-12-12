import csv
from pathlib import Path

from PIL import Image, ImageDraw
import pytest

from retrace.field_evaluation import FIELDS, paired_changes, read_manifest, summarize


TEMPLATE = Path(__file__).resolve().parents[1] / "datasets/field-evaluation/manifest.csv"


def create_fixture_collection(directory):
    """Create distinct synthetic files to check the collection protocol."""
    with TEMPLATE.open(encoding="utf-8", newline="") as source:
        rows = list(csv.DictReader(source))
    for i, row in enumerate(rows, 1):
        row.update(category="bottle", english="A blue bottle", kannada="ನೀಲಿ ಬಾಟಲಿ",
                   mixed="ನೀಲಿ bottle", query_conditions="Side view on a dark table")
        if row["status"] == "registered":
            row["inventory_conditions"] = "Front view in daylight"
        else:
            row["lookalike_of"] = f"F{i-18:02d}"
        for name in ("inventory_photo", "query_photo"):
            if not row[name]:
                continue
            path = directory / row[name]
            path.parent.mkdir(parents=True, exist_ok=True)
            inventory = name.startswith("inventory")
            image = Image.new("RGB", (112, 96), "white" if inventory else "#483d36")
            draw = ImageDraw.Draw(image)
            x = 24 if inventory else 37
            color = (20 + i * 5, 80 + i * 3, 220 - i * 6)
            draw.rounded_rectangle((x, 26, x + 38, 84), radius=6, fill=color)
            draw.rectangle((x + 9, 14, x + 27, 29), fill=color)
            draw.text((x + 6, 55), str(i), fill="black")
            image.save(path)
    manifest = directory / "manifest.csv"
    write_manifest(manifest, rows)
    return manifest, rows


def write_manifest(manifest, rows):
    with manifest.open("w", encoding="utf-8", newline="") as target:
        writer = csv.DictWriter(target, fieldnames=FIELDS)
        writer.writeheader()
        writer.writerows(rows)


def test_manifest_accepts_18_gallery_items_and_six_withheld(tmp_path):
    manifest, _ = create_fixture_collection(tmp_path)
    items = read_manifest(manifest)
    assert len(items) == 24
    assert sum(item.inventory is not None for item in items) == 18
    assert {item.ambiguity_pair for item in items} == {"", "P01", "P02", "P03"}
    assert all(item.inventory is None and item.lookalike_of for item in items[-6:])


def test_manifest_rejects_duplicate_and_outside_photos(tmp_path):
    manifest, rows = create_fixture_collection(tmp_path)
    rows[0]["query_photo"] = rows[0]["inventory_photo"]
    write_manifest(manifest, rows)
    with pytest.raises(ValueError, match="reuses an existing photo"):
        read_manifest(manifest)
    rows[0]["query_photo"] = "../outside.jpg"
    write_manifest(manifest, rows)
    with pytest.raises(ValueError, match="outside the collection folder"):
        read_manifest(manifest)


def test_report_counts_abstentions_as_misses_and_keeps_modes_separate():
    def case(status, mode, shown, rank=None, both=None):
        return {"status": status, "mode": mode, "language": "kannada", "shown": shown,
                "rank": rank, "both_visible": both}

    cases = [
        case("registered", "text_only", [], both=False),
        case("withheld", "text_only", ["wrong"]),
        case("registered", "photo_assisted", ["correct", "other"], rank=1, both=True),
        case("withheld", "photo_assisted", []),
    ]
    report = summarize(cases)
    assert report["text_only"]["kannada"] == {"rank_one": [0, 1], "false_suggestions": [1, 1],
                                              "coverage": [1, 2], "registered_coverage": [0, 1],
                                              "both_visible": [0, 1]}
    assert report["photo_assisted"]["all"] == {"rank_one": [1, 1], "false_suggestions": [0, 1],
                                               "coverage": [1, 2], "registered_coverage": [1, 1],
                                               "both_visible": [1, 1]}


def test_paired_changes_use_identity_and_language_to_match_results():
    registered = {"item_id": "one", "mode": "photo_assisted", "language": "kannada", "status": "registered",
                  "rank": 2, "shown": ["other", "one"]}
    withheld = {"item_id": "two", "mode": "photo_assisted", "language": "kannada", "status": "withheld",
                "rank": None, "shown": ["other"]}
    after = [{**withheld, "shown": []}, {**registered, "rank": 1, "shown": ["one", "other"]}]
    assert [(result["item_id"], result["after_rank"], result["after_shown"]) for result in
            paired_changes([registered, withheld], after)] == [("two", None, []), ("one", 1, ["one", "other"])]
