from io import BytesIO
from unittest.mock import patch

import numpy as np
from PIL import Image
import pytest

from retrace.encoders import Encoders, ModelUnavailable, has_kannada
from retrace.images import sanitize
from retrace.vectors import add, flat, hits, unit


def test_flat_uses_vector_ids_and_normalized_inner_product():
    index = flat(3)
    assert hits(index, [1, 0, 0], 5) == [[]]
    add(index, [999, 25, 183], [[2, 0, 0], [0, 8, 0], [-2, 0, 0]])
    assert hits(index, [4, 0, 0], 4) == [[(999, 1.0), (25, 0.0), (183, -1.0)]]


@pytest.mark.parametrize("bad", [[0, 0], [np.nan, 0], [np.inf, 0]])
def test_bad_embedding(bad):
    with pytest.raises(ValueError):
        unit(bad)


def test_upload_rejects_corruption_and_strips_exif():
    with pytest.raises(ValueError):
        sanitize(b"not a picture")
    exif = Image.Exif()
    exif[0x010E] = "private camera caption"
    data = BytesIO()
    Image.new("RGB", (64, 64), "black").save(data, "JPEG", exif=exif)
    clean = sanitize(data.getvalue())
    assert not Image.open(BytesIO(clean.jpeg)).getexif()


def test_checkpoint_failure_is_explicit():
    with patch("huggingface_hub.hf_hub_download", side_effect=OSError("offline")):
        with patch.dict("os.environ", {}, clear=True):
            with pytest.raises(ModelUnavailable, match="OpenCLIP"):
                Encoders("cpu").clip_text(["wallet"])


def test_detects_mixed_kannada():
    assert has_kannada("ನನ್ನ backpack")
    assert not has_kannada("a black backpack")
