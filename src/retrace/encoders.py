"""Lazy, local pretrained inference with explicit checkpoint identities."""
from contextlib import contextmanager
import logging
import os
from threading import RLock
from time import perf_counter

import numpy as np
from PIL import Image

from .language import LANGUAGE_MODES, ground_kannada, has_kannada
from .vectors import unit

CLIP_REPO = "laion/CLIP-ViT-B-32-laion2B-s34B-b79K"
CLIP_REV = "1a25a446712ba5ee05982a381eed697ef9b435cf"
CLIP_FILE = "open_clip_model.safetensors"
DINO_REPO = "facebook/dinov2-small"
DINO_REV = "ed25f3a31f01632728cabb09d1542f84ab7b0056"
MT_REPO = "Helsinki-NLP/opus-mt-mul-en"
MT_REV = "848eae0c1676cfce9bb791c200e8228e5a6396ff"
MODELS = {"semantic": (f"openclip-vit-b32:{CLIP_REV}", 512),
          "visual": (f"dinov2-vits14:{DINO_REV}", 384)}
log = logging.getLogger(__name__)


class ModelUnavailable(RuntimeError):
    pass



class Encoders:
    def __init__(self, device: str = "auto", *, translation_mode: str = "grounded"):
        if device not in {"auto", "mps", "cpu"}:
            raise ValueError("Device must be auto, mps or cpu.")
        if translation_mode not in LANGUAGE_MODES:
            raise ValueError(f"Unsupported translation mode: {translation_mode!r}.")
        self.translation_mode = translation_mode
        self.requested_device = device
        self.device = "cpu"
        self._accelerator_failed = False
        self._lock = RLock()
        self._clip = self._dino = self._translator = None
        self.last_ms: dict[str, float] = {}

    @contextmanager
    def _timed(self, label: str):
        start = perf_counter()
        try:
            yield
        finally:
            self.last_ms[label] = (perf_counter() - start) * 1000

    def _run(self, model, forward):
        import torch

        with torch.inference_mode():
            try:
                return unit(forward(self.device).float().cpu().numpy())
            except (NotImplementedError, RuntimeError) as exc:
                if self.device == "cpu":
                    raise ModelUnavailable("CPU model inference failed.") from exc
                log.warning("MPS model inference failed, retrying on CPU (%s).", type(exc).__name__)
                self.device = "cpu"
                self._accelerator_failed = True
                for loaded in (self._clip, self._dino):
                    if loaded:
                        loaded[0].to("cpu")
                model.to("cpu")
                return unit(forward("cpu").float().cpu().numpy())

    def _on_device(self, model):
        import torch

        if not self._accelerator_failed and self.requested_device != "cpu" and torch.backends.mps.is_available():
            self.device = "mps"
        try:
            return model.eval().to(self.device)
        except (NotImplementedError, RuntimeError):
            self.device = "cpu"
            self._accelerator_failed = True
            for loaded in (self._clip, self._dino):
                if loaded:
                    loaded[0].to("cpu")
            return model.eval().to("cpu")

    def _load_clip(self):
        if self._clip is None:
            try:
                import open_clip
                from huggingface_hub import hf_hub_download

                checkpoint = os.environ.get("RETRACE_CLIP_WEIGHTS") or hf_hub_download(
                    CLIP_REPO, CLIP_FILE, revision=CLIP_REV
                )
                model, _, preprocess = open_clip.create_model_and_transforms("ViT-B-32", pretrained=checkpoint)
                self._clip = (self._on_device(model), preprocess, open_clip.get_tokenizer("ViT-B-32"))
            except Exception as exc:
                raise ModelUnavailable(f"Could not load pinned OpenCLIP weights ({type(exc).__name__}).") from exc
        return self._clip

    def clip_images(self, images: list[Image.Image]) -> np.ndarray:
        import torch

        with self._lock, self._timed("clip_image"):
            model, preprocess, _ = self._load_clip()
            inputs = torch.stack([preprocess(image) for image in images])
            return self._run(model, lambda device: model.encode_image(inputs.to(device)))

    def translate(self, text: str, *, mode: str | None = None) -> str:
        """Prepare text for the English OpenCLIP text encoder."""
        selected = self.translation_mode if mode is None else mode
        if selected not in LANGUAGE_MODES:
            raise ValueError(f"Unsupported translation mode: {selected!r}.")
        if not has_kannada(text):
            return text
        with self._lock, self._timed("translation"):
            if selected == "grounded":
                grounded = ground_kannada(text)
                if grounded.has_grounding:
                    return grounded.text
            return self._marian_translate(text)

    def _marian_translate(self, text: str) -> str:
        import torch
        from transformers import MarianMTModel, MarianTokenizer

        if self._translator is None:
            try:
                tokenizer = MarianTokenizer.from_pretrained(MT_REPO, revision=MT_REV)
                model = MarianMTModel.from_pretrained(MT_REPO, revision=MT_REV).eval()
                self._translator = model, tokenizer
            except Exception as exc:
                raise ModelUnavailable(f"Could not load Kannada translation weights ({type(exc).__name__}).") from exc
        model, tokenizer = self._translator
        with torch.inference_mode():
            inputs = tokenizer([text], return_tensors="pt", truncation=True, max_length=192)
            output = model.generate(**inputs, max_new_tokens=96, num_beams=2)
            result = tokenizer.batch_decode(output, skip_special_tokens=True)[0].strip()
            if not result:
                raise ModelUnavailable("The Kannada translator returned an empty description.")
            return result

    def clip_text(self, texts: list[str], *, translate: bool = True) -> np.ndarray:
        with self._lock, self._timed("clip_text"):
            model, _, tokenizer = self._load_clip()
            inputs = tokenizer([self.translate(text) for text in texts] if translate else texts)
            return self._run(model, lambda device: model.encode_text(inputs.to(device)))

    def dino_images(self, images: list[Image.Image]) -> np.ndarray:
        with self._lock, self._timed("dino"):
            if self._dino is None:
                try:
                    from transformers import AutoImageProcessor, Dinov2Model

                    preprocess = AutoImageProcessor.from_pretrained(DINO_REPO, revision=DINO_REV, use_fast=False)
                    model = Dinov2Model.from_pretrained(DINO_REPO, revision=DINO_REV, use_safetensors=True)
                    self._dino = (self._on_device(model), preprocess)
                except Exception as exc:
                    raise ModelUnavailable(f"Could not load pinned DINOv2 weights ({type(exc).__name__}).") from exc
            model, preprocess = self._dino
            inputs = preprocess(images, return_tensors="pt")["pixel_values"]
            return self._run(model, lambda device: model(pixel_values=inputs.to(device)).last_hidden_state[:, 0])
