"""Wrinkled / crumpled page: random crease lines produce shading ridges plus a small
geometric displacement along each crease."""
from __future__ import annotations

import cv2
import numpy as np
from PIL import Image

from .common import to_float, to_image

CONDITION = "wrinkled"


def apply(img: Image.Image, rng: np.random.Generator, severity: float = 0.6) -> tuple[Image.Image, dict]:
    arr = to_float(img)
    h, w = arr.shape[:2]
    n_creases = int(3 + round(severity * 7))
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    shade = np.zeros((h, w), np.float32)
    dx = np.zeros((h, w), np.float32)
    dy = np.zeros((h, w), np.float32)
    creases = []
    for _ in range(n_creases):
        # crease = line through (cx, cy) with angle theta
        cx, cy = rng.uniform(0, w), rng.uniform(0, h)
        theta = rng.uniform(0, np.pi)
        nx, ny = -np.sin(theta), np.cos(theta)          # unit normal
        dist = (xx - cx) * nx + (yy - cy) * ny          # signed distance to crease
        width = rng.uniform(8, 30) * (0.6 + severity)
        depth = rng.uniform(0.04, 0.10) * (0.5 + severity)
        profile = np.exp(-(dist / width) ** 2)
        shade += depth * np.sign(dist) * profile        # one side lit, the other shadowed
        disp = rng.uniform(0.6, 2.2) * severity
        dx += disp * nx * profile
        dy += disp * ny * profile
        creases.append({"cx": cx, "cy": cy, "theta": theta, "width": width, "depth": depth, "displacement": disp})
    # low-frequency paper unevenness
    noise = cv2.GaussianBlur(rng.normal(0, 1, (h // 8 + 1, w // 8 + 1)).astype(np.float32), (0, 0), 3)
    noise = cv2.resize(noise, (w, h), interpolation=cv2.INTER_CUBIC) * 0.03 * severity
    warped = cv2.remap(arr, xx + dx, yy + dy, interpolation=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
    out = warped * (1.0 - shade[..., None] - noise[..., None])
    return to_image(out, img), {"n_creases": n_creases, "creases": creases}
