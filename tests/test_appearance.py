from PIL import Image, ImageDraw
import pytest

from retrace.appearance import description_color, foreground_colors


@pytest.mark.parametrize(("description", "color"), [
    ("A green travel umbrella with a red handle.", "green"),
    ("Navy blue laptop backpack. Gray buckle.", "blue"),
    ("The bottle is light grey.", "gray"),
    ("A gray zipper on a blue school backpack.", "blue"),
    ("A black and blue backpack", None),
    ("A grey-blue rucksack", None),
    ("A blue or green umbrella", None),
    ("The backpack was not black", None),
    ("A red backpack with black pockets or a black backpack.", None),
    ("Small white logo on the front.", None),
])
def test_scopes_explicit_color_to_item(description, color):
    assert description_color(description) == color


def studio_photo(color):
    image = Image.new("RGB", (200, 160), "white")
    ImageDraw.Draw(image).rectangle((45, 15, 155, 145), fill=color)
    return image


def test_require_reliable_foreground_in_all_views():
    assert foreground_colors([studio_photo((45, 87, 166))]) == ["blue"]
    assert foreground_colors([studio_photo((45, 87, 166)), studio_photo((80, 80, 80))]) == ["blue", "gray"]
    assert foreground_colors([studio_photo((45, 87, 166)), Image.new("RGB", (96, 96), "white")]) == []
    assert foreground_colors([Image.new("RGB", (96, 96), "blue")]) == []
