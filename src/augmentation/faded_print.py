"""Faded print: low toner / aged thermal paper. Ink is lightened non-uniformly (streaky
toner bands), strokes thin out, and the paper yellows slightly."""
from __future__ import annotations

import cv2
import numpy as np
from PIL import Image

from .common import to_float, to_image

CONDITION = "faded_print"


def apply(img: Image.Image, rng: np.random.Generator, severity: float = 0.6) -> tuple[Image.Image, dict]:
    arr = to_float(img)
    h, w = arr.shape[:2]
    fade = 0.35 + 0.45 * severity                      # how much ink darkness is lost
    # toner bands along the paper feed direction (vertical variation across x)
    n_bands = int(rng.integers(2, 6))
    band = np.ones(w, np.float32)
    for _ in range(n_bands):
        c, s = rng.uniform(0, w), rng.uniform(w * 0.05, w * 0.2)
        band -= rng.uniform(0.1, 0.35) * severity * np.exp(-((np.arange(w) - c) / s) ** 2)
    band = np.clip(band, 0.3, 1.0)
    ink = 1.0 - arr.mean(axis=2)                       # 0 paper .. 1 black
    # thin strokes slightly (erode ink)
    erode_px = 1 if severity > 0.5 else 0
    if erode_px:
        ink = cv2.erode(ink, np.ones((2, 2), np.uint8))
    ink_faded = ink * (1.0 - fade) * band[None, :]
    speckle = rng.uniform(0.85, 1.0, (h, w)).astype(np.float32)   # patchy toner coverage
    ink_faded *= speckle
    paper = np.array([1.0, 0.98, 0.93], np.float32)
    out = paper[None, None, :] * (1.0 - ink_faded[..., None])
    return to_image(out, img), {"fade": fade, "n_bands": n_bands, "stroke_erosion_px": erode_px}
