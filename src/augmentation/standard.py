"""Re-implementations of the dataset's own five degradations (blur, skew, photocopy,
low_light, fax) following the recipes in the dataset card. They are used for the
synthetic master documents so that every document type covers every condition.
Dataset pages keep the dataset's original degraded images."""
from __future__ import annotations

import io

import cv2
import numpy as np
from PIL import Image

from .common import to_float, to_image


def _jpeg(img: Image.Image, quality: int) -> Image.Image:
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=int(quality))
    buf.seek(0)
    out = Image.open(buf).convert("RGB")
    out.info["dpi"] = img.info.get("dpi", (150, 150))
    return out


def blur(img: Image.Image, rng: np.random.Generator, severity: float = 0.6):
    sigma = float(1.6 + 0.6 * severity * rng.uniform(0.8, 1.0))
    out = cv2.GaussianBlur(to_float(img), (0, 0), sigma)
    return to_image(out, img), {"sigma_px": sigma}


def skew(img: Image.Image, rng: np.random.Generator, severity: float = 0.6):
    mag = 2.0 + 3.0 * severity * rng.uniform(0.8, 1.0)
    angle = float(mag if rng.random() < 0.5 else -mag)
    out = img.convert("RGB").rotate(angle, resample=Image.BICUBIC, fillcolor=(255, 255, 255))
    out.info["dpi"] = img.info.get("dpi", (150, 150))
    return out, {"angle_deg": angle}


def photocopy(img: Image.Image, rng: np.random.Generator, severity: float = 0.6):
    g = to_float(img).mean(axis=2)
    contrast = 1.6
    g = np.clip((g - 0.5) * contrast + 0.5, 0, 1)
    h, w = g.shape
    grad = np.linspace(0, 1, w)[None, :] * rng.uniform(0.05, 0.15) * severity
    g = np.clip(g - grad, 0, 1)
    speck_rate = 0.002
    specks = rng.random((h, w)) < speck_rate
    g[specks] = rng.uniform(0, 0.3, specks.sum())
    q = int(29 - 11 * severity)
    out = to_image(np.repeat(g[..., None], 3, axis=2), img)
    return _jpeg(out, q), {"contrast": contrast, "speck_rate": speck_rate, "jpeg_quality": q}


def low_light(img: Image.Image, rng: np.random.Generator, severity: float = 0.6):
    arr = to_float(img)
    h, w = arr.shape[:2]
    gamma = float(1.8 + 0.5 * severity)
    exposure = float(0.6 - 0.15 * severity)
    arr = (arr ** gamma) * exposure
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    r = np.sqrt(((xx - w / 2) / (w / 2)) ** 2 + ((yy - h / 2) / (h / 2)) ** 2)
    vignette = 0.35
    arr *= (1 - vignette * np.clip(r - 0.3, 0, 1))[..., None]
    arr *= np.array([1.0, 0.92, 0.78], np.float32)  # warm tint
    noise_sd = float(0.025 + 0.015 * severity)
    arr += rng.normal(0, noise_sd, arr.shape).astype(np.float32)
    return _jpeg(to_image(arr, img), 70), {"gamma": gamma, "exposure": exposure, "vignette": vignette,
                                           "noise_sd": noise_sd, "jpeg_quality": 70}


def fax(img: Image.Image, rng: np.random.Generator, severity: float = 0.6):
    g = to_float(img).mean(axis=2)
    h, w = g.shape
    factor = 98 / 204
    small = cv2.resize(g, (w, max(1, int(h * factor))), interpolation=cv2.INTER_AREA)
    threshold = int(150 + 20 * rng.uniform(0, 1))
    b = (small * 255 >= threshold).astype(np.float32)
    flip_rate = 0.004
    flips = rng.random(b.shape) < flip_rate
    b[flips] = 1 - b[flips]
    streaks = int(rng.integers(2, 6))
    for _ in range(streaks):
        y = int(rng.integers(0, b.shape[0]))
        b[y, :] = 0 if rng.random() < 0.5 else 1
    up = cv2.resize(b, (w, h), interpolation=cv2.INTER_NEAREST)
    return to_image(np.repeat(up[..., None], 3, axis=2), img), {
        "vertical_resample": round(factor, 4), "threshold": threshold, "flip_rate": flip_rate, "streaks": streaks}
