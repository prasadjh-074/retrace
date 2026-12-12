"""Image attributes in separate provenance from human-verified item metadata."""
from dataclasses import dataclass
from io import BytesIO
from math import exp
import re
import subprocess

import numpy as np
from PIL import Image, ImageOps
from scipy.fft import dctn

from .appearance import PALETTE, description_color, foreground_colors
from .contracts import CATEGORIES
from .encoders import Encoders, has_kannada
from .language import ground_kannada
from .security import redact

CATEGORY_PROMPTS = {
    "backpack": "a backpack or rucksack", "wallet": "a leather wallet or card holder",
    "umbrella": "a folded or open umbrella", "bottle": "a water bottle or flask",
    "headphones": "headphones or wireless earbuds", "electronics": "a small electronic accessory or charger",
    "other": "an object such as a toy or miscellaneous personal belonging",
}


@dataclass(frozen=True)
class Vector:
    space: str
    channel: str
    embedding: np.ndarray


@dataclass
class Bundle:
    vectors: list[Vector]
    inferred: dict
    hashes: list[str]


def color_names(image: Image.Image) -> list[str]:
    crop = ImageOps.fit(image, (64, 64))
    pixels = np.asarray(crop, dtype=np.float32)[8:-8, 8:-8].reshape((-1, 3))
    palette = np.array(list(PALETTE.values()))
    distances = ((pixels[:, None, :] - palette[None, :, :]) ** 2).sum(axis=2)
    counts = np.bincount(distances.argmin(axis=1), minlength=len(palette))
    ids = np.argsort(-counts, kind="stable")[:3]
    return [list(PALETTE)[i] for i in ids if counts[i] >= .12 * len(pixels)]


def image_quality(image: Image.Image) -> dict:
    gray = np.asarray(ImageOps.fit(image.convert("L"), (128, 128)), dtype=np.float32) / 255.0
    laplacian = 4 * gray[1:-1, 1:-1] - gray[:-2, 1:-1] - gray[2:, 1:-1] - gray[1:-1, :-2] - gray[1:-1, 2:]
    brightness = float(gray.mean())
    sharpness = float(laplacian.var())
    clipped = float(((gray <= .02) | (gray >= .98)).mean())
    exposure = max(0.0, 1 - 1.4 * abs(brightness - .5) - .5 * clipped)
    quality = exposure * (1 - exp(-1200 * sharpness))
    return {"score": quality, "brightness": brightness, "sharpness": sharpness, "clipped": clipped}


def phash(image: Image.Image) -> str:
    gray = np.asarray(image.convert("L").resize((32, 32), Image.Resampling.LANCZOS), dtype=np.float32)
    coefficients = dctn(gray, norm="ortho")[:8, :8].reshape(-1)
    bits = coefficients > np.median(coefficients[1:])
    bits[0] = False
    return np.packbits(bits).tobytes().hex()


def hamming(a: str, b: str) -> int:
    return (int(a, 16) ^ int(b, 16)).bit_count()


def ocr_tokens(image: Image.Image) -> list[str] | None:
    buffer = BytesIO()
    image.save(buffer, "PNG")
    try:
        result = subprocess.run(["tesseract", "stdin", "stdout", "-l", "eng", "--psm", "11"],
                                input=buffer.getvalue(), capture_output=True, timeout=5, check=True)
    except (OSError, subprocess.SubprocessError):
        return None
    text = redact(result.stdout.decode("utf-8", errors="replace")).casefold().replace("[redacted]", "")
    return sorted(set(re.findall(r"\b[a-z][a-z0-9-]{2,20}\b", text)))[:30]


def detail_crops(image: Image.Image) -> list[Image.Image]:
    w, h = image.size
    return [image.crop(tuple(int(v) for v in box)) for box in (
        (.12*w, .12*h, .72*w, .72*h), (.28*w, .12*h, .88*w, .72*h),
        (.12*w, .28*h, .72*w, .88*h), (.28*w, .28*h, .88*w, .88*h),
    )]


class FeaturePipeline:
    def __init__(self, encoders: Encoders, *, visual: bool = True, regions: bool = False, ocr: bool = True):
        self.encoders = encoders
        self.visual = visual
        self.regions = regions
        self.ocr = ocr
        self._category_text = None

    def encode(self, images: list[Image.Image], text: str = "", *, translate: bool = True) -> Bundle:
        vectors = []
        inferred = {}
        if text.strip():
            normalized = self.encoders.translate(text) if translate else text
            vectors.append(Vector("semantic", "text", self.encoders.clip_text([normalized], translate=False)[0]))
            # A free-form translation fallback can hallucinate a primary color.
            color_text = ground_kannada(text).text if has_kannada(text) and translate else text
            if color := description_color(color_text):
                inferred["query_color"] = color
        if images:
            semantic = self.encoders.clip_images(images)
            vectors.extend(Vector("semantic", "image", vector) for vector in semantic)
            if self.visual:
                vectors.extend(Vector("visual", "image", vector) for vector in self.encoders.dino_images(images))
                if self.regions:
                    crops = [crop for image in images for crop in detail_crops(image)]
                    vectors.extend(Vector("visual", "detail", vector) for vector in self.encoders.dino_images(crops))
            quality = [image_quality(image) for image in images]
            colors = list(dict.fromkeys(name for image in images for name in color_names(image)))
            if self._category_text is None:
                self._category_text = self.encoders.clip_text(
                    ["a photograph of " + CATEGORY_PROMPTS[category] for category in CATEGORIES]
                )
            scores = (semantic @ self._category_text.T).mean(axis=0)
            category = CATEGORIES[int(np.argmax(scores))]
            inferred.update(color=" ".join(colors), quality=quality, category=category)
            if reliable_colors := foreground_colors(images):
                inferred["foreground_colors"] = reliable_colors
            if self.ocr:
                readings = [ocr_tokens(image) for image in images]
                if any(reading is not None for reading in readings):
                    words = sorted({token for reading in readings if reading for token in reading})
                    inferred["ocr"] = " ".join(words[:40])
                    inferred["visible_details"] = " ".join(words[:8])
        return Bundle(vectors, inferred, [phash(image) for image in images])
