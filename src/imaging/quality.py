"""Image-quality measurements and a heuristic scan-condition detector.

The degradation score feeds the mock OCR provider's noise model and the "detected
condition" shown in the dashboard. It is computed from pixels only.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass

import cv2
import numpy as np
from PIL import Image

from .features import ANALYSIS_WIDTH, estimate_skew, ink_mask, normalize_background, to_gray


@dataclass
class QualityReport:
    brightness: float          # 90th percentile gray level (paper brightness), 0..1
    ink_level: float           # typical gray level of ink pixels, 0..1
    contrast: float            # brightness - ink_level
    sharpness: float           # mean of the strongest 1% gradients
    noise: float               # robust noise estimate in background areas
    binary_fraction: float     # share of pixels that are pure black/white
    skew_deg: float
    ink_ratio: float
    saturation: float          # colour cast (warm tint in low-light photos)
    degradation: float         # combined 0 (pristine) .. 1 (unreadable)
    detected_condition: str

    def to_dict(self) -> dict:
        return asdict(self)


def _clip01(x: float) -> float:
    return float(min(1.0, max(0.0, x)))


def assess(img: Image.Image) -> QualityReport:
    rgb = np.asarray(img.convert("RGB"), dtype=np.float32) / 255.0
    full_w = rgb.shape[1]
    scale_w = min(full_w, 1000)
    h = int(rgb.shape[0] * scale_w / full_w)
    rgb_s = cv2.resize(rgb, (scale_w, h), interpolation=cv2.INTER_AREA)
    gray = cv2.cvtColor(rgb_s, cv2.COLOR_RGB2GRAY)

    brightness = float(np.percentile(gray, 90))
    dark = gray[gray < brightness - 0.12]          # candidate ink pixels
    ink_level = float(np.percentile(dark, 20)) if dark.size > 50 else brightness
    contrast = brightness - ink_level
    gx = cv2.Sobel(gray, cv2.CV_32F, 1, 0, ksize=3) / 4.0
    gy = cv2.Sobel(gray, cv2.CV_32F, 0, 1, ksize=3) / 4.0
    mag = np.sqrt(gx * gx + gy * gy)
    top = np.sort(mag.flatten())[-max(10, mag.size // 100):]
    sharpness = float(top.mean() / max(contrast, 0.05))
    # noise: residual after a median filter, on light (background) pixels only
    med = cv2.medianBlur((gray * 255).astype(np.uint8), 3).astype(np.float32) / 255.0
    bgmask = gray > (brightness - 0.15)
    resid = np.abs(gray - med)[bgmask]
    noise = float(resid.mean()) if resid.size else 0.0
    full_gray = rgb.mean(axis=2)                       # full resolution: resizing invents gray levels
    binary_fraction = float(((full_gray < 0.03) | (full_gray > 0.97)).mean())
    sat = float(np.mean(rgb_s.max(axis=2) - rgb_s.min(axis=2)))

    g_small = to_gray(img, ANALYSIS_WIDTH)
    mask = ink_mask(normalize_background(g_small))
    ink_ratio = float(mask.mean())
    skew = estimate_skew(mask)

    # component scores in [0,1]; anchors calibrated on the dataset sample (docs/metrics.md)
    blur_c = _clip01((1.0 - sharpness) / 0.35)          # clean ~1.1, blur ~0.75
    dark_c = _clip01((0.80 - brightness) / 0.45)        # clean 1.0, low light ~0.45
    contrast_c = _clip01((0.60 - contrast) / 0.40)      # clean ~0.74, faded / low light ~0.22
    noise_c = _clip01((noise - 0.0025) / 0.006)         # clean <0.002, photocopy ~0.004-0.007
    skew_c = _clip01((abs(skew) - 0.5) / 14.0)
    binary_c = 0.45 if binary_fraction > 0.995 else 0.0  # fax: thresholded to pure black/white
    parts = [0.75 * blur_c, 0.6 * dark_c, 0.7 * contrast_c, 0.6 * noise_c, 0.45 * skew_c, binary_c]
    degradation = 1.0 - float(np.prod([1.0 - p for p in parts]))

    report = QualityReport(
        brightness=round(brightness, 4), ink_level=round(ink_level, 4), contrast=round(contrast, 4),
        sharpness=round(sharpness, 4), noise=round(noise, 4), binary_fraction=round(binary_fraction, 4),
        skew_deg=skew, ink_ratio=round(ink_ratio, 5), saturation=round(sat, 4),
        degradation=round(degradation, 4), detected_condition="unknown",
    )
    report.detected_condition = detect_condition(report)
    return report


def detect_condition(q: QualityReport) -> str:
    """Heuristic label for the dominant degradation. Not used for scoring."""
    if q.ink_ratio < 0.002:
        return "blank"
    if q.binary_fraction > 0.995:
        return "fax"
    if q.brightness < 0.62 or (q.saturation > 0.06 and q.brightness < 0.8):
        return "low_light"
    if abs(q.skew_deg) >= 6:
        return "rotation"
    if abs(q.skew_deg) >= 1.0:
        return "skew"
    if q.ink_level > 0.68:
        return "faded_print"
    if q.sharpness < 0.95:
        return "blur"
    if q.noise > 0.0035:
        return "photocopy"
    return "clean"
