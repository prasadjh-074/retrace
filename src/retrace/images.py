"""Bounded image decoding shared by the CLI and HTTP upload paths."""
from dataclasses import dataclass
from hashlib import sha256
from io import BytesIO
from pathlib import Path

from PIL import Image, ImageOps, UnidentifiedImageError

MAX_IMAGE_BYTES = 8 * 1024 * 1024
MAX_PIXELS = 16_000_000
FORMATS = {"JPEG", "PNG", "WEBP"}


@dataclass(frozen=True)
class Photo:
    image: Image.Image
    jpeg: bytes
    digest: str


def sanitize(data: bytes) -> Photo:
    if not data or len(data) > MAX_IMAGE_BYTES:
        raise ValueError("A photo must contain between 1 byte and 8 MiB.")
    try:
        with Image.open(BytesIO(data)) as source:
            if source.format not in FORMATS or getattr(source, "is_animated", False):
                raise ValueError("Use a single-frame JPEG, PNG or WebP photo.")
            width, height = source.size
            if width * height > MAX_PIXELS or min(width, height) < 32:
                raise ValueError("Photos must be at least 32 pixels per side and at most 16 megapixels.")
            image = ImageOps.exif_transpose(source).convert("RGB")
            image.thumbnail((1600, 1600), Image.Resampling.LANCZOS)
    except (UnidentifiedImageError, Image.DecompressionBombError, OSError, SyntaxError) as exc:
        raise ValueError("The photo is corrupt or unsupported.") from exc
    # A new RGB image and an explicit encoder keep metadata out of stored files.
    clean = Image.frombytes("RGB", image.size, image.tobytes())
    buffer = BytesIO()
    clean.save(buffer, "JPEG", quality=88, optimize=True)
    jpeg = buffer.getvalue()
    return Photo(clean, jpeg, sha256(jpeg).hexdigest())


def read_photo(path: Path) -> Photo:
    with path.open("rb") as source:
        return sanitize(source.read(MAX_IMAGE_BYTES + 1))
