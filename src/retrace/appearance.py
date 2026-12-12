"""Conservative body-color clues from descriptions and studio-style photographs."""
import re

import numpy as np
from PIL import Image, ImageOps

PALETTE = {
    "black": (30, 29, 33), "gray": (128, 128, 128), "white": (235, 235, 232),
    "red": (176, 39, 46), "pink": (223, 120, 162), "purple": (105, 62, 126),
    "blue": (42, 85, 168), "green": (57, 128, 75), "yellow": (229, 207, 38),
    "orange": (216, 122, 47), "brown": (108, 71, 54),
}
COLOR_ALIASES = {color: color for color in PALETTE} | {"grey": "gray", "navy blue": "blue", "navy": "blue"}
COLORS = r"navy blue|navy|black|gr[ae]y|white|red|pink|purple|blue|green|yellow|orange|brown"
ITEMS = (r"backpacks?|rucksacks?|schoolbags?|bags?|wallets?|umbrellas?|bottles?|flasks?|"
         r"headphones?|earbuds?|headsets?|chargers?|cables?|adapters?|power banks?")
MODIFIERS = (r"school|sports?|travel|camera|laptop|rain|folding|water|plastic|metal|steel|"
             r"leather|wireless|wired|over-ear|in-ear|charging|usb|compact|small|large|"
             r"dark|light|bright|pale")
COLOR_ITEM = re.compile(rf"\b(?P<color>{COLORS})(?:\s+(?:{MODIFIERS})){{0,3}}\s+(?:{ITEMS})\b")
ITEM_COLOR = re.compile(rf"\b(?:{ITEMS})\s+(?:is|was)\s+(?:dark\s+|light\s+)?(?P<color>{COLORS})\b")
ANY_COLOR = re.compile(rf"\b(?:{COLORS})\b")
UNCERTAIN = re.compile(r"\b(?:not|no longer|except|rather than|maybe|possibly|perhaps|or)\b")
COORDINATED = re.compile(rf"\b(?:{COLORS})\s*(?:and|&|/|-)\s*(?:{COLORS})\b")
NEUTRALS = {"black", "gray", "white"}


def description_color(text: str) -> str | None:
    """Recognize a single explicit item color while leaving detail colors separate."""
    candidates = set()
    for clause in re.split(r"[.!?;\n]", text.casefold()):
        matches = list(COLOR_ITEM.finditer(clause)) + list(ITEM_COLOR.finditer(clause))
        if not matches:
            continue
        if UNCERTAIN.search(clause) or COORDINATED.search(clause):
            return None
        for match in matches:
            prefix = clause[:match.start()].rstrip()
            if prefix.endswith(("-", "/")) or re.search(r"\b(?:and|or)\s*$", prefix):
                if ANY_COLOR.search(prefix):
                    return None
            candidates.add(COLOR_ALIASES[match["color"]])
    return next(iter(candidates)) if len(candidates) == 1 else None


def _photo_colors(image: Image.Image) -> set[str]:
    view = ImageOps.contain(image.convert("RGB"), (96, 96), Image.Resampling.LANCZOS)
    pixels = np.asarray(view, dtype=np.float32)
    if min(view.size) < 16:
        return set()
    rim = np.concatenate((pixels[0], pixels[-1], pixels[:, 0], pixels[:, -1]))
    backdrop = np.median(rim, axis=0)
    # A light, near-neutral border supports removal of a uniform backdrop.
    if min(backdrop) < 180 or np.ptp(backdrop) > 14:
        return set()
    if np.mean(np.linalg.norm(rim - backdrop, axis=1) <= 22) < .90:
        return set()
    foreground = pixels[np.linalg.norm(pixels - backdrop, axis=2) > 34]
    if not .15 <= len(foreground) / (view.width * view.height) <= .82:
        return set()

    # Strict concentration prevents varied objects, reflections, and clutter
    # from becoming decisive color evidence.
    chromatic = np.ptp(foreground, axis=1) > 24
    if np.mean(chromatic) <= .12:
        neutral_palette = sorted(NEUTRALS)
        refs = np.array([PALETTE[name] for name in neutral_palette])
        closest = ((foreground[~chromatic, None] - refs) ** 2).sum(axis=2).argmin(axis=1)
        shares = np.bincount(closest, minlength=len(neutral_palette)) / len(closest)
        colors = {name for name, share in zip(neutral_palette, shares) if share >= .15}
        return colors if shares.max() >= .82 else NEUTRALS.copy()
    names = [name for name in PALETTE if name not in NEUTRALS]
    refs = np.array([PALETTE[name] for name in names])
    colored = foreground[chromatic]
    closest = ((colored[:, None] - refs) ** 2).sum(axis=2).argmin(axis=1)
    shares = np.bincount(closest, minlength=len(names)) / len(foreground)
    dominant = int(shares.argmax())
    return {names[dominant]} if shares[dominant] >= .82 else set()


def foreground_colors(images: list[Image.Image]) -> list[str]:
    """Return plausible colors only when every supplied photo is conclusive."""
    views = [_photo_colors(image) for image in images]
    return sorted(set().union(*views)) if views and all(views) else []
