"""Rotation: a page placed noticeably crooked (larger angle than the dataset's 2-5 deg skew)."""
from __future__ import annotations

import numpy as np
from PIL import Image

CONDITION = "rotation"


def apply(img: Image.Image, rng: np.random.Generator, severity: float = 0.6) -> tuple[Image.Image, dict]:
    magnitude = 6.0 + 8.0 * severity * rng.uniform(0.8, 1.0)
    angle = float(magnitude if rng.random() < 0.5 else -magnitude)
    out = img.convert("RGB").rotate(angle, resample=Image.BICUBIC, expand=False, fillcolor=(255, 255, 255))
    out.info["dpi"] = img.info.get("dpi", (150, 150))
    return out, {"angle_deg": angle}
