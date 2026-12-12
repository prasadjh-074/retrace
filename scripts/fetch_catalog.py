"""Materialize a licensed ABO catalog sample for demo and taxonomy coverage."""
import argparse
import csv
from pathlib import Path
import re
from urllib.parse import quote
from urllib.request import urlopen

from retrace.images import MAX_IMAGE_BYTES, sanitize

LISTING = re.compile(r"[A-Z0-9]{10}\Z")
IMAGE = re.compile(r"[A-Za-z0-9+_-]{6,32}\Z")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path, default=Path("datasets/abo-catalog-supplement.csv"))
    parser.add_argument("--output", type=Path, default=Path("runtime/abo-catalog"))
    args = parser.parse_args()
    count = 0
    with args.manifest.open() as source:
        for row in csv.DictReader(source):
            listing, item = row["listing_id"], row["image_id"]
            if not LISTING.fullmatch(listing) or not IMAGE.fullmatch(item):
                raise ValueError("Invalid catalog identifier.")
            folder = args.output / row["category"]
            if row["category"] not in {"backpack", "wallet", "umbrella", "bottle", "headphones", "electronics"}:
                raise ValueError("Unknown catalog category.")
            photo = folder / f"{listing}-{int(row['catalog_position'])}.jpg"
            if not photo.is_file():
                url = "https://m.media-amazon.com/images/I/" + quote(item, safe="") + "._SL500_.jpg"
                with urlopen(url, timeout=20) as response:
                    sanitized = sanitize(response.read(MAX_IMAGE_BYTES + 1))
                folder.mkdir(parents=True, exist_ok=True)
                photo.write_bytes(sanitized.jpeg)
            count += 1
    print(f"Prepared {count} catalog images. Retain the dataset attribution with the downloaded subset.")


if __name__ == "__main__":
    main()
