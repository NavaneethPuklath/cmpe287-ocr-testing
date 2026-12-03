"""Back-page show-through: a mirrored, blurred, faint copy of the reverse side bleeds
through thin paper. The reverse side is the page itself shifted (or a provided image)."""
from __future__ import annotations

import cv2
import numpy as np
from PIL import Image

from .common import to_float, to_image

CONDITION = "show_through"


def apply(img: Image.Image, rng: np.random.Generator, severity: float = 0.6,
          back: Image.Image | None = None) -> tuple[Image.Image, dict]:
    arr = to_float(img)
    h, w = arr.shape[:2]
    if back is not None:
        back_arr = to_float(back.resize((w, h)))
        back_source = "provided"
    else:
        # simulate a different reverse side: vertically shifted copy of the page itself
        shift = int(rng.uniform(0.15, 0.45) * h)
        back_arr = np.roll(arr, shift, axis=0)
        back_source = f"self_shift_{shift}px"
    mirrored = back_arr[:, ::-1, :]
    blur_sigma = float(rng.uniform(1.0, 2.5))
    mirrored = cv2.GaussianBlur(mirrored, (0, 0), blur_sigma)
    opacity = float(0.12 + 0.30 * severity * rng.uniform(0.8, 1.0))
    darkness = 1.0 - mirrored.mean(axis=2, keepdims=True)       # ink of the back page
    paper_tint = np.array([1.0, 0.985, 0.95], np.float32)       # slightly yellow thin paper
    out = arr * paper_tint * (1.0 - opacity * darkness)
    return to_image(out, img), {"opacity": opacity, "blur_sigma": blur_sigma, "back_source": back_source}
