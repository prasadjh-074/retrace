from unittest.mock import Mock

import pytest

from retrace.encoders import Encoders
from retrace.language import ground_kannada


def test_grounded_projection_keeps_item_colors_in_order():
    projected = ground_kannada("ನನ್ನ ಕಂದು ಚರ್ಮದ ಹಣದ ಚೀಲ ಕಾಣುತ್ತಿಲ್ಲ. ಒಳಗೆ ಎರಡು ವಿಭಾಗಗಳಿವೆ.")
    assert projected.has_grounding
    assert projected.text == "brown leather wallet. inside two compartment"


def test_grounded_projection_handles_code_switch_and_joiners():
    assert ground_kannada("ನನ್ನ Sony WH-1000XM5 ಹೆಡ್‌ಫೋನ್ ಕಳೆದುಹೋಗಿದೆ. ನೀಲಿ sticker.").text == (
        "Sony WH-1000XM5 headphones. blue sticker"
    )
    assert ground_kannada("ನನ್ನ Bose headphones").has_grounding
    assert ground_kannada("ನೀಲಿ ನೀರಿನ ಬಾಟಲಿಯಲ್ಲಿ ಚಿಕ್ಕ ಲೋಗೋ ಇದೆ").text == (
        "blue water bottle small logo"
    )


def test_grounded_projection_preserves_explicit_negation():
    assert ground_kannada("ಹಸಿರು ಅಲ್ಲ, ನೀಲಿ ಛತ್ರಿ").text == "not green, blue umbrella"
    assert ground_kannada("ಮಳೆ ಕೊಡೆ, ಜಿಪ್ ಜೇಬುಗಳಿಲ್ಲ").text == (
        "umbrella, without zippered pocket"
    )


def test_translation_modes_keep_legacy_comparable_and_english_unchanged(monkeypatch):
    encoder = Encoders("cpu")
    legacy = Mock(return_value="legacy translation")
    monkeypatch.setattr(encoder, "_marian_translate", legacy)
    assert encoder.translate("black backpack") == "black backpack"
    assert encoder.translate("ನನ್ನ ಹಳದಿ ಕೊಡೆ") == "yellow umbrella"
    legacy.assert_not_called()
    assert encoder.translate("ನನ್ನ ಹಳದಿ ಕೊಡೆ", mode="marian") == "legacy translation"
    assert encoder.translate("ಯಾವುದು ಗೊತ್ತಾಗುತ್ತಿಲ್ಲ") == "legacy translation"
    assert legacy.call_count == 2
    with pytest.raises(ValueError, match="Unsupported translation mode"):
        encoder.translate("ನನ್ನ ಹಳದಿ ಕೊಡೆ", mode="unrecognized")
