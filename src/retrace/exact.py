"""Run Phase 1 exact retrieval locally with a directory of real photographs."""
import argparse
import json
from itertools import batched
from pathlib import Path
from time import perf_counter

from .encoders import Encoders, ModelUnavailable
from .images import read_photo
from .vectors import add, flat, hits, pool


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("gallery", type=Path, help="Directory containing JPEG, PNG or WebP photographs")
    parser.add_argument("--image", type=Path, action="append", default=[])
    parser.add_argument("--text")
    parser.add_argument("--device", choices=("auto", "mps", "cpu"), default="auto")
    parser.add_argument("--k", type=int, default=5)
    args = parser.parse_args()
    if not args.image and not (args.text or "").strip():
        parser.error("Provide --image, --text, or both.")
    if not args.gallery.is_dir() or not 1 <= args.k <= 100:
        parser.error("Supply an existing gallery directory and k between 1 and 100.")
    gallery = sorted(p for p in args.gallery.iterdir()
                     if p.is_file() and p.suffix.lower() in {".jpg", ".jpeg", ".png", ".webp"})
    encoder = Encoders(args.device)
    index = flat(512)
    start = perf_counter()
    try:
        for batch in batched(enumerate(gallery), 16):
            ids, paths = zip(*batch)
            add(index, list(ids), encoder.clip_images([read_photo(path).image for path in paths]))
        build_ms = (perf_counter() - start) * 1000
        channels = []
        if args.image:
            channels.append(pool(encoder.clip_images([read_photo(path).image for path in args.image])))
        if args.text:
            channels.append(encoder.clip_text([args.text])[0])
        query = pool(channels)
        start = perf_counter()
        ranked = hits(index, query, args.k)[0]
        print(json.dumps({
            "device": encoder.device, "gallery_size": len(gallery), "build_ms": build_ms,
            "search_ms": (perf_counter() - start) * 1000, "inference_ms": encoder.last_ms,
            "hits": [{"file": str(gallery[row_id]), "cosine": score} for row_id, score in ranked],
        }, indent=2))
    except (OSError, ValueError, ModelUnavailable) as exc:
        parser.exit(1, f"{exc}\n")


if __name__ == "__main__":
    main()
