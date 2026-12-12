"""Conservative Kannada-to-English projection for visual lost-property search."""

from dataclasses import dataclass
import re
from unicodedata import normalize

LANGUAGE_MODES = ("grounded", "marian")

# Phrases are whole words. Basic case endings let the same lexical entry cover
# common forms without prefix matching unrelated Kannada words.
ITEMS = {
    "backpack": ("ಬೆನ್ನುಚೀಲ", "ಬೆನ್ನು ಚೀಲ", "ಬ್ಯಾಕ್ ಪ್ಯಾಕ್", "ಬ್ಯಾಕ್‌ಪ್ಯಾಕ್", "ಬೆನ್ನು ಬ್ಯಾಗ್", "ರಕ್ಸಾಕ್"),
    "bag": ("ಬ್ಯಾಗ್", "ಬ್ಯಾಗು", "ಚೀಲ"),
    "handbag": ("ಕೈಚೀಲ", "ಕೈ ಚೀಲ", "ಹ್ಯಾಂಡ್ ಬ್ಯಾಗ್", "ಹ್ಯಾಂಡ್‌ಬ್ಯಾಗ್"),
    "luggage": ("ಸೂಟ್ಕೇಸ್", "ಸೂಟ್‌ಕೇಸ್", "ಟ್ರಾಲಿ ಬ್ಯಾಗ್"),
    "wallet": ("ಪರ್ಸ್", "ಪರ್ಸು", "ವಾಲೆಟ್", "ಹಣದ ಚೀಲ", "ಹಣದ ಪರ್ಸ್", "ಹಣದ ಚೀಲಿಕೆ"),
    "card holder": ("ಕಾರ್ಡ್ ಹೋಲ್ಡರ್", "ಕಾರ್ಡು ಹೋಲ್ಡರ್"),
    "umbrella": ("ಛತ್ರಿ", "ಕೊಡೆ", "ಅಂಬ್ರೆಲ್ಲಾ", "ಮಳೆ ಕೊಡೆ"),
    "water bottle": ("ನೀರಿನ ಬಾಟಲಿ", "ನೀರು ಬಾಟಲಿ", "ನೀರಿನ ಬಾಟಲ್", "ವಾಟರ್ ಬಾಟಲ್"),
    "bottle": ("ಬಾಟಲಿ", "ಬಾಟಲ್", "ಬಾಟಲು"),
    "flask": ("ಫ್ಲಾಸ್ಕ್", "ಥರ್ಮಾಸ್"),
    "mug": ("ಮಗ್",),
    "cup": ("ಕಪ್", "ಲೋಟ"),
    "jug": ("ಹೂಜಿ", "ಜಗ್"),
    "headphones": ("ಹೆಡ್‌ಫೋನ್", "ಹೆಡ್ ಫೋನ್", "ಹೆಡ್‌ಫೋನ್ಸ್", "ಹೆಡ್ ಫೋನ್ಸ್", "ಹೆಡ್‌ಸೆಟ್", "ಹೆಡ್ಫೋನ್"),
    "earbuds": ("ಇಯರ್‌ಬಡ್ಸ್", "ಇಯರ್ ಬಡ್ಸ್", "ಇಯರ್‌ಫೋನ್", "ಇಯರ್ ಫೋನ್"),
    "phone": ("ಫೋನ್", "ಮೊಬೈಲ್", "ಮೊಬೈಲ್ ಫೋನ್"),
    "charger": ("ಚಾರ್ಜರ್", "ಚಾರ್ಜರ್ ಅಡಾಪ್ಟರ್"),
    "adapter": ("ಅಡಾಪ್ಟರ್", "ಅಡ್ಯಾಪ್ಟರ್"),
    "power bank": ("ಪವರ್ ಬ್ಯಾಂಕ್", "ಪವರ್‌ಬ್ಯಾಂಕ್"),
    "USB cable": ("ಯುಎಸ್‌ಬಿ ಕೇಬಲ್", "ಯುಎಸ್ ಬಿ ಕೇಬಲ್", "ಯುಎಸ್‌ಬಿ ತಂತಿ"),
    "laptop": ("ಲ್ಯಾಪ್‌ಟಾಪ್", "ಲ್ಯಾಪ್ ಟಾಪ್", "ಲ್ಯಾಪ್ಟಾಪ್"),
    "mouse": ("ಮೌಸ್", "ಇಲಿ"),
    "key": ("ಕೀ", "ಕೀಲಿ", "ಬೀಗದ ಕೈ", "ಕೀಲಿಕೈ"),
    "watch": ("ಗಡಿಯಾರ", "ಕೈಗಡಿಯಾರ", "ವಾಚ್"),
    "glasses": ("ಕನ್ನಡಕ", "ಗ್ಲಾಸ್"),
    "book": ("ಪುಸ್ತಕ",),
    "case": ("ಕವಚ", "ಕೇಸ್"),
    "box": ("ಪೆಟ್ಟಿಗೆ", "ಬಾಕ್ಸ್"),
    "can": ("ಲೋಹದ ಡಬ್ಬಿ", "ಡಬ್ಬಿ", "ಕ್ಯಾನ್"),
    "jar": ("ಜಾಡಿ", "ಜಾರ್"),
    "ball": ("ಚೆಂಡು",),
    "toy": ("ಆಟಿಕೆ", "ಗೊಂಬೆ"),
    "toy car": ("ಆಟಿಕೆ ಕಾರು", "ಆಟಿಕೆಯ ಕಾರು", "ಕಾರಿನ ಗೊಂಬೆ"),
    "cat": ("ಬೆಕ್ಕು", "ಬೆಕ್ಕಿನ"),
    "duck": ("ಬಾತುಕೋಳಿ", "ಬಾತುಕೋಳಿ", "ಬಾತುಕೋಳಿಯ"),
    "tank": ("ಟ್ಯಾಂಕ್", "ಟ್ಯಾಂಕರ್"),
    "shoe": ("ಶೂ", "ಬೂಟು", "ಪಾದರಕ್ಷೆ"),
    "ring": ("ಉಂಗುರ",),
    "stapler": ("ಸ್ಟೇಪ್ಲರ್",),
    "tray": ("ತಟ್ಟೆ", "ಟ್ರೇ"),
    "pouch": ("ಪೌಚ್",),
    "tool": ("ಸಾಧನ",),
}
DETAILS = {
    "black": ("ಕಪ್ಪು", "ಕಪ್ಪಾಗಿದೆ", "ಕರಿ", "ಕರಿಯ"),
    "white": ("ಬಿಳಿ", "ಬಿಳಿಯ", "ಬಿಳುಪು"),
    "gray": ("ಬೂದು", "ಗ್ರೇ"),
    "silver": ("ಬೆಳ್ಳಿ", "ಬೆಳ್ಳಿಯ", "ಸಿಲ್ವರ್"),
    "gold": ("ಚಿನ್ನದ", "ಬಂಗಾರದ", "ಗೋಲ್ಡ್"),
    "red": ("ಕೆಂಪು", "ಕೆಂಪಾಗಿದೆ"),
    "orange": ("ಕಿತ್ತಳೆ", "ಕಿತ್ತಳೆ ಬಣ್ಣದ", "ಆರೆಂಜ್"),
    "yellow": ("ಹಳದಿ", "ಹಳದಿಯ"),
    "green": ("ಹಸಿರು", "ಹಸಿರಿನ", "ಹಸಿರಾಗಿದೆ", "ಗ್ರೀನ್"),
    "blue": ("ನೀಲಿ", "ನೀಲಿಯ", "ಬ್ಲೂ"),
    "navy blue": ("ಕಡು ನೀಲಿ", "ಗಾಢ ನೀಲಿ", "ನೇವಿ ಬ್ಲೂ"),
    "pink": ("ಗುಲಾಬಿ", "ಗುಲಾಬಿ ಬಣ್ಣದ", "ಪಿಂಕ್"),
    "purple": ("ನೇರಳೆ", "ಪರ್ಪಲ್"),
    "brown": ("ಕಂದು", "ಬ್ರೌನ್"),
    "beige": ("ಬೇಜ್",),
    "dark": ("ಗಾಢ", "ಕಡು"),
    "light": ("ತಿಳಿ", "ತಿಳಿಯಾದ"),
    "small": ("ಚಿಕ್ಕ", "ಸಣ್ಣ", "ಕಿರು", "ಪುಟ್ಟ"),
    "large": ("ದೊಡ್ಡ", "ಬೃಹತ್"),
    "long": ("ಉದ್ದ", "ಉದ್ದವಾದ"),
    "short": ("ಗಿಡ್ಡ",),
    "round": ("ಗುಂಡು", "ದುಂಡು", "ವೃತ್ತಾಕಾರ", "ವೃತ್ತಾಕಾರದ"),
    "flat": ("ಚಪ್ಪಟೆ", "ಚಪ್ಪಟೆಯಾದ"),
    "rectangular": ("ಆಯತಾಕಾರ", "ಆಯತಾಕಾರದ"),
    "folded": ("ಮಡಚುವ", "ಮಡಚಿದ", "ಮಡಚಬಹುದಾದ"),
    "compact": ("ಕಾಂಪ್ಯಾಕ್ಟ್", "ಅಡಕವಾದ"),
    "transparent": ("ಪಾರದರ್ಶಕ",),
    "clear": ("ಸ್ವಚ್ಛ",),
    "shiny": ("ಹೊಳೆಯುವ", "ಹೊಳಪು"),
    "leather": ("ಚರ್ಮದ", "ಚರ್ಮ", "ಲೆದರ್"),
    "plastic": ("ಪ್ಲಾಸ್ಟಿಕ್",),
    "steel": ("ಉಕ್ಕು", "ಉಕ್ಕಿನ", "ಸ್ಟೀಲ್"),
    "stainless steel": ("ಸ್ಟೇನ್ಲೆಸ್ ಸ್ಟೀಲ್", "ಸ್ಟೇನ್‌ಲೆಸ್ ಸ್ಟೀಲ್", "ತುಕ್ಕು ಹಿಡಿಯದ ಉಕ್ಕು"),
    "metal": ("ಲೋಹ", "ಲೋಹದ"),
    "wooden": ("ಮರದ", "ಮರದಿಂದ"),
    "rubber": ("ರಬ್ಬರ್",),
    "cloth": ("ಬಟ್ಟೆ", "ಬಟ್ಟೆಯ"),
    "fabric": ("ಫ್ಯಾಬ್ರಿಕ್",),
    "school": ("ಶಾಲೆ", "ಶಾಲಾ", "ಸ್ಕೂಲ್"),
    "sports": ("ಕ್ರೀಡೆ", "ಕ್ರೀಡಾ", "ಸ್ಪೋರ್ಟ್ಸ್"),
    "camera": ("ಕ್ಯಾಮೆರಾ", "ಕ್ಯಾಮರಾ"),
    "travel": ("ಪ್ರಯಾಣದ", "ಪ್ರವಾಸದ", "ಟ್ರಾವೆಲ್"),
    "wireless": ("ವೈರ್‌ಲೆಸ್", "ವೈರ್ ಲೆಸ್", "ನಿಸ್ತಂತು"),
    "waterproof": ("ಜಲನಿರೋಧಕ", "ವಾಟರ್‌ಪ್ರೂಫ್"),
    "zippered pocket": ("ಜಿಪ್ ಜೇಬು", "ಜಿಪ್ಪಿನ ಜೇಬು", "ಜಿಪ್ಪರ್ ಜೇಬು"),
    "zipper": ("ಜಿಪ್", "ಜಿಪ್ಪು", "ಜಿಪ್ಪರ್", "ಜಿಪರ್"),
    "pocket": ("ಜೇಬು", "ಕಿಸೆ", "ಪಾಕೆಟ್"),
    "compartment": ("ವಿಭಾಗ", "ಕಂಪಾರ್ಟ್‌ಮೆಂಟ್"),
    "strap": ("ಸ್ಟ್ರಾಪ್", "ಪಟ್ಟಿ", "ಪಟ್ಟಿಗಳು", "ಭುಜದ ಪಟ್ಟಿ"),
    "shoulder strap": ("ಭುಜದ ಪಟ್ಟೆ", "ಭುಜದ ಪಟ್ಟಿಗಳು"),
    "mesh pocket": ("ಜಾಲರಿ ಜೇಬು", "ಜಾಲರಿ ಕಿಸೆ", "ಮೆಶ್ ಪಾಕೆಟ್"),
    "mesh": ("ಜಾಲರಿ", "ಜಾಲರಿಯ"),
    "lace": ("ಲೇಸ್",),
    "elastic cord": ("ಎಲಾಸ್ಟಿಕ್ ದಾರ", "ಎಳೆ ಹಗ್ಗ", "ಸ್ಥಿತಿಸ್ಥಾಪಕ ದಾರ"),
    "cord": ("ದಾರ", "ಹಗ್ಗ"),
    "wire": ("ವೈರ್", "ಕೇಬಲ್", "ತಂತಿ"),
    "handle": ("ಹಿಡಿ", "ಹಿಡಿಕೆ", "ಹಿಡಿಕೆಯು", "ಹ್ಯಾಂಡಲ್"),
    "handle loop": ("ಹಿಡಿಕೆಯ ಲೂಪ್", "ಹ್ಯಾಂಡಲ್ ಲೂಪ್"),
    "cap": ("ಕ್ಯಾಪ್", "ಮುಚ್ಚಳ", "ಮುಚ್ಚಳದ"),
    "lid": ("ಮುಚ್ಚುಳ", "ಲಿಡ್"),
    "button": ("ಬಟನ್", "ಗುಂಡಿ"),
    "buckle": ("ಬಕಲ್",),
    "hook": ("ಕೊಕ್ಕೆ", "ಹುಕ್"),
    "port": ("ಪೋರ್ಟ್",),
    "microphone": ("ಮೈಕ್", "ಮೈಕ್ರೋಫೋನ್"),
    "spout": ("ಮೂತಿ", "ಸ್ಪೌಟ್"),
    "holes": ("ರಂಧ್ರ", "ತೂತು"),
    "label": ("ಲೇಬಲ್", "ಚೀಟಿ"),
    "logo": ("ಲೋಗೋ", "ಲಾಂಛನ", "ಚಿಹ್ನೆ"),
    "mark": ("ಗುರುತು", "ಮಚ್ಚೆ", "ಗುರುತಿನ"),
    "sticker": ("ಸ್ಟಿಕ್ಕರ್", "ಅಂಟು ಚೀಟಿ"),
    "letters": ("ಅಕ್ಷರ", "ಅಕ್ಷರಗಳು", "ಬರಹ", "ಬರೆದಿದೆ"),
    "stripes": ("ಪಟ್ಟೆ", "ಗೆರೆ", "ಗೆರೆಗಳು", "ಪಟ್ಟೆಗಳು"),
    "pattern": ("ಮಾದರಿ", "ವಿನ್ಯಾಸ"),
    "dots": ("ಚುಕ್ಕೆಗಳು", "ಚುಕ್ಕೆ"),
    "checkered": ("ಚೌಕಳಿ", "ಚೌಕಾಕಾರದ ಗೆರೆ"),
    "floral": ("ಹೂವಿನ", "ಹೂಗಳ"),
    "flower": ("ಹೂವು", "ಹೂ"),
    "fruit": ("ಹಣ್ಣು", "ಹಣ್ಣಿನ"),
    "apple": ("ಸೇಬು", "ಸೇಬಿನ"),
    "leaf": ("ಎಲೆ", "ಎಲೆಯ"),
    "scratch": ("ಗೀರು",),
    "broken": ("ಮುರಿದ", "ಮುರಿದಿದೆ"),
    "new": ("ಹೊಸ",),
    "old": ("ಹಳೆಯ",),
    "rain": ("ಮಳೆ", "ಮಳೆಯ"),
    "front": ("ಮುಂದು", "ಮುಂದೆ", "ಮುಂಭಾಗ", "ಮುಂಭಾಗದ"),
    "back": ("ಹಿಂದೆ", "ಹಿಂಭಾಗ", "ಹಿಂಭಾಗದ"),
    "side": ("ಬದಿ", "ಪಕ್ಕ", "ಬದಿಯ", "ಪಕ್ಕದ", "ಅಂಚು"),
    "top": ("ಮೇಲೆ", "ಮೇಲಿನ", "ಮೇಲ್ಭಾಗ"),
    "lower": ("ಕೆಳಗೆ", "ಕೆಳಗಿನ", "ಕೆಳಭಾಗ"),
    "right": ("ಬಲ", "ಬಲಗಡೆ"),
    "left": ("ಎಡ", "ಎಡಗಡೆ"),
    "corner": ("ಮೂಲೆ", "ಮೂಲೆಯ"),
    "inside": ("ಒಳಗಿನ", "ಒಳಗೆ", "ಒಳಭಾಗ"),
    "outside": ("ಹೊರಗಿನ", "ಹೊರಗೆ"),
}
CONNECTIVES = {
    "and": ("ಮತ್ತು", "ಹಾಗೂ"),
    "with": ("ಜೊತೆಗೆ", "ಸಹಿತ"),
    "not": ("ಅಲ್ಲ", "ಅಲ್ಲದ"),
    "without": ("ಇಲ್ಲ", "ಇಲ್ಲದೆ", "ಇಲ್ಲದ"),
    "several": ("ಹಲವು", "ಕೆಲವು"),
    "two": ("ಎರಡು",),
    "three": ("ಮೂರು",),
}
SUFFIXES = tuple(sorted((
    "ಗಳೊಂದಿಗೆ", "ಗಳಿಲ್ಲ", "ಗಳಿವೆ", "ಗಳಿಗೆ", "ಗಳಿಂದ", "ಗಳಲ್ಲಿ", "ಗಳನ್ನು", "ಗಳು", "ಗಳ",
    "ಯಲ್ಲಿ", "ದಲ್ಲಿ", "ವಿದೆ", "ಯಿದೆ", "ಕ್ಕೆ", "ದಿಂದ", "ಯಿಂದ", "ನಲ್ಲಿ",
    "ವನ್ನು", "ಯನ್ನು", "ನ್ನು", "ಗಿ", "ದ", "ಯ", "ಲ್ಲಿ", "ಗೆ", "ಇದೆ",
), key=len, reverse=True))
JOINERS = str.maketrans("", "", "\u200c\u200d\u200b")
TOKENS = re.compile(r"[\u0c80-\u0cff]+|[a-zA-Z0-9]+(?:[._/'’-][a-zA-Z0-9]+)*|[.,;!?]")
BOUNDARIES = {".", ",", ";", "!", "?"}
LATIN_ITEMS = {item.casefold().split()[-1] for item in ITEMS}
LATIN_ITEMS.update(word + "s" for word in tuple(LATIN_ITEMS) if not word.endswith("s"))
WORDS = {
    tuple(normalize("NFC", alias.translate(JOINERS)).split()): (english, category)
    for vocabulary, category in ((ITEMS, "item"), (DETAILS, "detail"), (CONNECTIVES, "connective"))
    for english, aliases in vocabulary.items() for alias in aliases
}
MAX_PHRASE = max(map(len, WORDS))


@dataclass(frozen=True)
class KannadaSearchTerms:
    text: str
    has_grounding: bool


def has_kannada(text: str) -> bool:
    return any("\u0c80" <= char <= "\u0cff" for char in text)


def _lookup(phrase: tuple[str, ...]):
    direct = WORDS.get(phrase)
    if direct:
        return direct
    word = phrase[-1]
    if has_kannada(word):
        for suffix in SUFFIXES:
            if word.endswith(suffix) and len(word) > len(suffix):
                stem = phrase[:-1] + (word[:-len(suffix)],)
                match = WORDS.get(stem)
                if match:
                    english, category = match
                    return (f"without {english}", category) if suffix == "ಗಳಿಲ್ಲ" else match
    return None


def ground_kannada(text: str) -> KannadaSearchTerms:
    """Project recognized apparel, item and visual terms into OpenCLIP English.

    Dropped words and unknown language context make this a retrieval query
    adapter. Punctuation keeps distinct source clauses apart. A meaningful
    product anchor lets this short, deterministic path bypass Marian.
    """
    tokens = tuple(TOKENS.findall(normalize("NFC", text.translate(JOINERS))))
    index = 0
    pieces: list[str] = []
    item_anchor = False
    while index < len(tokens):
        token = tokens[index]
        if token in BOUNDARIES:
            if pieces and pieces[-1] not in BOUNDARIES:
                pieces.append(token)
            index += 1
            continue
        if not has_kannada(token):
            pieces.append(token)
            item_anchor |= token.casefold() in LATIN_ITEMS
            index += 1
            continue
        candidate = None
        matched = 1
        for size in range(min(MAX_PHRASE, len(tokens) - index), 0, -1):
            candidate = _lookup(tokens[index:index + size])
            if candidate:
                matched = size
                break
        if candidate:
            english, category = candidate
            if english in {"not", "without"} and pieces and pieces[-1] not in BOUNDARIES:
                pieces.insert(len(pieces) - 1, english)
            else:
                pieces.append(english)
            item_anchor |= category == "item"
        index += matched
    projected = " ".join(pieces).strip(" ,.;!?")
    for mark in BOUNDARIES:
        projected = projected.replace(" " + mark, mark)
    return KannadaSearchTerms(projected, item_anchor)
