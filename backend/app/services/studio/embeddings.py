"""Visual features for comparing generated images and video frames with approved references.

Two embedders share one interface:

* ``local`` (default): Articog's own features computed with OpenCV on the server: a coarse colour
  layout in Lab, an HSV colour histogram and an edge-orientation histogram. They are good at "is this
  the same product, outfit or place in roughly the same framing", weak at identity across very
  different poses.
* ``dinov2``: Meta's DINOv2 image features (Apache-2.0 code and weights). It needs ``torch`` and
  ``transformers`` installed and the model files downloaded to ``DINOV2_MODEL_PATH`` beforehand;
  Articog never downloads models at run time.

Similarity is cosine similarity mapped to 0-1. Scores from different embedders are not comparable,
so every stored vector records which embedder made it.
"""

from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Protocol, Sequence

import numpy as np

from app.core.config import get_settings

LOCAL_EMBEDDER = "local-v1"


class EmbedderUnavailable(RuntimeError):
    pass


class Embedder(Protocol):
    name: str

    def embed(self, rgb: np.ndarray) -> list[float]:
        """Return one L2-normalised vector for an RGB image (H x W x 3, uint8)."""


def _cv2():
    import cv2  # local import keeps module import cheap for tests that never embed

    return cv2


def _normalise(vector: np.ndarray) -> np.ndarray:
    norm = float(np.linalg.norm(vector))
    return vector / norm if norm > 0 else vector


@dataclass(frozen=True)
class LocalEmbedder:
    name: str = LOCAL_EMBEDDER

    def embed(self, rgb: np.ndarray) -> list[float]:
        cv2 = _cv2()
        image = np.ascontiguousarray(rgb[..., :3], dtype=np.uint8)
        lab = cv2.cvtColor(cv2.resize(image, (8, 8), interpolation=cv2.INTER_AREA), cv2.COLOR_RGB2LAB)
        layout = _normalise(lab.astype(np.float64).flatten() / 255.0 - 0.5)
        hsv = cv2.cvtColor(cv2.resize(image, (64, 64), interpolation=cv2.INTER_AREA), cv2.COLOR_RGB2HSV)
        histogram = cv2.calcHist([hsv], [0, 1, 2], None, [8, 4, 4], [0, 180, 0, 256, 0, 256]).flatten()
        histogram = _normalise(np.sqrt(histogram.astype(np.float64)))
        gray = cv2.cvtColor(cv2.resize(image, (64, 64), interpolation=cv2.INTER_AREA), cv2.COLOR_RGB2GRAY).astype(np.float64)
        gx = cv2.Sobel(gray, cv2.CV_64F, 1, 0, ksize=3)
        gy = cv2.Sobel(gray, cv2.CV_64F, 0, 1, ksize=3)
        magnitude = np.hypot(gx, gy)
        angle = (np.arctan2(gy, gx) % np.pi) / np.pi * 8
        bins = np.minimum(angle.astype(int), 7)
        edges = np.zeros((4, 4, 8))
        for row in range(4):
            for col in range(4):
                cell_bins = bins[row * 16:(row + 1) * 16, col * 16:(col + 1) * 16].flatten()
                cell_mag = magnitude[row * 16:(row + 1) * 16, col * 16:(col + 1) * 16].flatten()
                edges[row, col] = np.bincount(cell_bins, weights=cell_mag, minlength=8)
        edges = _normalise(edges.flatten())
        # Weights: layout and colour describe "same thing, same look"; edges describe shape.
        vector = np.concatenate([layout * 0.45, histogram * 0.30, edges * 0.25])
        return [round(float(value), 5) for value in _normalise(vector)]


class Dinov2Embedder:
    def __init__(self, model_path: str) -> None:
        if not model_path or not Path(model_path).exists():
            raise EmbedderUnavailable("DINOV2_MODEL_PATH is not set to a downloaded DINOv2 model folder.")
        try:
            import torch  # type: ignore[import-not-found]
            from transformers import AutoImageProcessor, AutoModel  # type: ignore[import-not-found]
        except ImportError as error:
            raise EmbedderUnavailable("DINOv2 needs the torch and transformers packages installed.") from error
        self._torch = torch
        self._processor = AutoImageProcessor.from_pretrained(model_path, local_files_only=True)
        self._model = AutoModel.from_pretrained(model_path, local_files_only=True).eval()
        self.name = f"dinov2:{Path(model_path).name}"

    def embed(self, rgb: np.ndarray) -> list[float]:
        with self._torch.no_grad():
            inputs = self._processor(images=np.ascontiguousarray(rgb[..., :3]), return_tensors="pt")
            output = self._model(**inputs)
            vector = output.last_hidden_state[:, 0, :].squeeze(0).cpu().numpy().astype(np.float64)
        return [round(float(value), 5) for value in _normalise(vector)]


@lru_cache(maxsize=1)
def _dinov2(model_path: str) -> Dinov2Embedder:
    return Dinov2Embedder(model_path)


def get_embedder() -> Embedder:
    settings = get_settings()
    if settings.consistency_embedder == "dinov2":
        return _dinov2(settings.dinov2_model_path)
    return LocalEmbedder()


def similarity(first: Sequence[float] | None, second: Sequence[float] | None) -> float | None:
    if not first or not second or len(first) != len(second):
        return None
    a = np.asarray(first, dtype=np.float64)
    b = np.asarray(second, dtype=np.float64)
    cosine = float(np.dot(_normalise(a), _normalise(b)))
    return round(max(0.0, min(1.0, cosine)), 4)


def read_image_rgb(path: Path, max_side: int = 1600) -> np.ndarray:
    cv2 = _cv2()
    data = np.fromfile(str(path), dtype=np.uint8)
    image = cv2.imdecode(data, cv2.IMREAD_COLOR)
    if image is None:
        raise ValueError("The image could not be decoded.")
    height, width = image.shape[:2]
    scale = min(1.0, max_side / max(height, width))
    if scale < 1.0:
        image = cv2.resize(image, (int(width * scale), int(height * scale)), interpolation=cv2.INTER_AREA)
    return cv2.cvtColor(image, cv2.COLOR_BGR2RGB)
