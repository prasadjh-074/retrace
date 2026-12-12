from PIL import Image, ImageDraw

from retrace.features import color_names, detail_crops, hamming, image_quality, phash


def test_color_quality_and_perceptual_hash():
    plain = Image.new("RGB", (100, 150), "#204d9e")
    detailed = plain.copy()
    draw = ImageDraw.Draw(detailed)
    for i in range(0, 100, 10):
        draw.line((i, 0, i, 150), fill="white", width=2)
    assert color_names(plain)[0] == "blue"
    assert image_quality(detailed)["sharpness"] > image_quality(plain)["sharpness"]
    assert hamming(phash(detailed), phash(detailed.copy())) == 0
    assert len(detail_crops(detailed)) == 4
