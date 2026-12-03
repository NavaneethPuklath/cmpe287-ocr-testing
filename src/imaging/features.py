"""Visual and layout features used by the document matcher.

Pipeline: grayscale -> background normalisation (removes vignette / low light /
show-through tint) -> ink mask -> deskew -> crop to content -> fixed-size features.

None of these features look at file names or dataset identifiers.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass

import cv2
import numpy as np
from PIL import Image

ANALYSIS_WIDTH = 400


@dataclass
class PageFeatures:
    width_px: int
    height_px: int
    aspect: float
    skew_deg: float
    ink_ratio: float
    phash: str
    dhash: str
    thumb: list[float]          # 48x64 blurred ink map, flattened
    grid: list[float]           # 16x12 ink density grid
    row_profile: list[float]    # 96 bins
    col_profile: list[float]    # 64 bins
    blocks: list[list[float]]   # text blocks [x0,y0,x1,y1] normalised to the content box
    block_grid: list[int]       # 32x24 occupancy

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> "PageFeatures":
        return cls(**{k: d[k] for k in cls.__dataclass_fields__})


def to_gray(img: Image.Image, width: int = ANALYSIS_WIDTH) -> np.ndarray:
    g = np.asarray(img.convert("L"), dtype=np.float32) / 255.0
    h = max(1, int(round(g.shape[0] * width / g.shape[1])))
    return cv2.resize(g, (width, h), interpolation=cv2.INTER_AREA)


def normalize_background(gray: np.ndarray) -> np.ndarray:
    """Divide by an estimated background so that page shading and dim light flatten out."""
    k = max(3, (gray.shape[1] // 25) | 1)
    bg = cv2.dilate(gray, np.ones((k, k), np.uint8))           # max filter removes dark text
    bg = cv2.GaussianBlur(bg, (0, 0), k / 2)
    return np.clip(gray / np.maximum(bg, 1e-3), 0.0, 1.0)


def ink_mask(norm: np.ndarray) -> np.ndarray:
    """Binary ink mask robust to faded toner, show-through, fax streaks and gutter shadows."""
    lo = float(np.percentile(norm, 0.3))
    if lo > 0.90:                       # darkest pixels are almost white: blank / washed-out page
        return np.zeros(norm.shape, dtype=bool)
    norm = np.clip((norm - lo) / (1.0 - lo), 0.0, 1.0)   # contrast stretch: faded ink becomes dark
    u8 = (norm * 255).astype(np.uint8)
    thr, _ = cv2.threshold(u8, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    thr = min(thr, 0.75 * 255)          # faint show-through / paper texture is not ink
    mask = (u8 < thr).astype(np.uint8)
    mask = cv2.medianBlur(mask * 255, 3) > 0          # isolated specks (toner, fax bit flips)
    return _drop_artifacts(mask)


def _drop_artifacts(mask: np.ndarray) -> np.ndarray:
    """Remove components that touch the page border (shadows, scanner edges) and long
    one-pixel-high rules spanning the page (fax scan-line streaks)."""
    h, w = mask.shape
    n, labels, stats, _ = cv2.connectedComponentsWithStats(mask.astype(np.uint8), connectivity=8)
    keep = np.ones(n, dtype=bool)
    keep[0] = False
    for i in range(1, n):
        x, y, bw, bh, area = stats[i]
        touches = x == 0 or y == 0 or x + bw >= w or y + bh >= h
        if touches and (bw > 0.15 * w or bh > 0.15 * h):
            keep[i] = False
        elif bw > 0.6 * w and bh <= 3:
            keep[i] = False
    return keep[labels]


def _rotate(arr: np.ndarray, angle: float, fill: float) -> np.ndarray:
    h, w = arr.shape[:2]
    m = cv2.getRotationMatrix2D((w / 2, h / 2), angle, 1.0)
    return cv2.warpAffine(arr, m, (w, h), flags=cv2.INTER_LINEAR, borderValue=fill)


def estimate_skew(mask: np.ndarray, max_angle: float = 15.0) -> float:
    """Projection-profile skew estimate in degrees (positive = counter-clockwise)."""
    if mask.sum() < 50:
        return 0.0
    small = mask.astype(np.float32)
    if small.shape[1] > 300:
        h = int(small.shape[0] * 300 / small.shape[1])
        small = cv2.resize(small, (300, h), interpolation=cv2.INTER_AREA)

    def score(a: float) -> float:
        prof = _rotate(small, a, 0.0).sum(axis=1)
        return float(np.var(prof))

    coarse = np.arange(-max_angle, max_angle + 0.01, 1.0)
    best = max(coarse, key=score)
    fine = np.arange(best - 1.0, best + 1.01, 0.2)
    return float(round(max(fine, key=score), 2))


def _content_box(mask: np.ndarray) -> tuple[int, int, int, int]:
    ys, xs = np.nonzero(mask)
    h, w = mask.shape
    if len(xs) < 20:
        return 0, 0, w, h
    # robust bounds: ignore isolated specks (photocopy toner, fax flips)
    x0, x1 = np.percentile(xs, [0.5, 99.5]).astype(int)
    y0, y1 = np.percentile(ys, [0.5, 99.5]).astype(int)
    pad = 4
    return max(0, x0 - pad), max(0, y0 - pad), min(w, x1 + pad + 1), min(h, y1 + pad + 1)


def _phash(gray: np.ndarray) -> str:
    small = cv2.resize(gray, (32, 32), interpolation=cv2.INTER_AREA).astype(np.float32)
    d = cv2.dct(small)[:8, :8].flatten()[1:]
    bits = d > np.median(d)
    return "".join("1" if b else "0" for b in bits) + "0"


def _dhash(gray: np.ndarray) -> str:
    small = cv2.resize(gray, (9, 8), interpolation=cv2.INTER_AREA)
    bits = (small[:, 1:] > small[:, :-1]).flatten()
    return "".join("1" if b else "0" for b in bits)


def _blocks(mask: np.ndarray) -> list[list[float]]:
    h, w = mask.shape
    m = mask.astype(np.uint8)
    m = cv2.dilate(m, np.ones((3, max(3, w // 40)), np.uint8))   # merge characters into lines
    m = cv2.dilate(m, np.ones((max(3, h // 120), 3), np.uint8))   # merge lines into blocks
    n, _labels, stats, _ = cv2.connectedComponentsWithStats(m, connectivity=8)
    out = []
    min_area = 0.0008 * w * h
    for i in range(1, n):
        x, y, bw, bh, area = stats[i]
        if area >= min_area:
            out.append([x / w, y / h, (x + bw) / w, (y + bh) / h])
    out.sort(key=lambda b: (round(b[1], 2), b[0]))
    return out


def _block_grid(blocks: list[list[float]], gw: int = 24, gh: int = 32) -> np.ndarray:
    g = np.zeros((gh, gw), dtype=np.uint8)
    for x0, y0, x1, y1 in blocks:
        g[int(y0 * gh):max(int(y0 * gh) + 1, int(np.ceil(y1 * gh))),
          int(x0 * gw):max(int(x0 * gw) + 1, int(np.ceil(x1 * gw)))] = 1
    return g


def prepare(img: Image.Image) -> tuple[np.ndarray, np.ndarray, float]:
    """Return (normalised gray, ink mask) after deskew and content crop, plus skew angle."""
    gray = to_gray(img)
    norm = normalize_background(gray)
    mask = ink_mask(norm)
    angle = estimate_skew(mask)
    if abs(angle) >= 0.4:
        # estimate_skew returns the rotation that best aligns text lines, so apply it directly
        norm = _rotate(norm, angle, 1.0)
        mask = ink_mask(norm)
    x0, y0, x1, y1 = _content_box(mask)
    return norm[y0:y1, x0:x1], mask[y0:y1, x0:x1], angle


def extract_features(img: Image.Image) -> PageFeatures:
    w, h = img.size
    norm, mask, angle = prepare(img)
    maskf = mask.astype(np.float32)
    thumb = cv2.GaussianBlur(cv2.resize(maskf, (48, 64), interpolation=cv2.INTER_AREA), (0, 0), 1.0)
    grid = cv2.resize(maskf, (12, 16), interpolation=cv2.INTER_AREA)
    rows = cv2.resize(maskf.mean(axis=1, keepdims=True), (1, 96), interpolation=cv2.INTER_AREA).flatten()
    cols = cv2.resize(maskf.mean(axis=0, keepdims=True), (64, 1), interpolation=cv2.INTER_AREA).flatten()
    blocks = _blocks(mask)
    return PageFeatures(
        width_px=w, height_px=h, aspect=round(h / w, 4), skew_deg=angle,
        ink_ratio=round(float(maskf.mean()) if maskf.size else 0.0, 5),
        phash=_phash(norm), dhash=_dhash(norm),
        thumb=[round(float(v), 4) for v in thumb.flatten()],
        grid=[round(float(v), 4) for v in grid.flatten()],
        row_profile=[round(float(v), 4) for v in rows],
        col_profile=[round(float(v), 4) for v in cols],
        blocks=[[round(v, 4) for v in b] for b in blocks],
        block_grid=_block_grid(blocks).flatten().tolist(),
    )


# Similarity primitives ------------------------------------------------------------

def correlation(a, b) -> float:
    a = np.asarray(a, dtype=np.float64)
    b = np.asarray(b, dtype=np.float64)
    if a.size == 0 or a.shape != b.shape:
        return 0.0
    a = a - a.mean()
    b = b - b.mean()
    den = np.sqrt((a * a).sum() * (b * b).sum())
    return float((a * b).sum() / den) if den > 1e-12 else 0.0


def hash_similarity(h1: str, h2: str) -> float:
    if not h1 or len(h1) != len(h2):
        return 0.0
    return 1.0 - sum(c1 != c2 for c1, c2 in zip(h1, h2)) / len(h1)


def dice(a, b) -> float:
    a = np.asarray(a, dtype=bool)
    b = np.asarray(b, dtype=bool)
    s = a.sum() + b.sum()
    return float(2 * (a & b).sum() / s) if s else 1.0


def visual_similarity(f1: PageFeatures, f2: PageFeatures) -> float:
    c = max(0.0, correlation(f1.thumb, f2.thumb))
    return 0.6 * c + 0.2 * hash_similarity(f1.phash, f2.phash) + 0.2 * hash_similarity(f1.dhash, f2.dhash)


def layout_similarity(f1: PageFeatures, f2: PageFeatures) -> float:
    grid = max(0.0, correlation(f1.grid, f2.grid))
    prof = max(0.0, 0.5 * correlation(f1.row_profile, f2.row_profile) + 0.5 * correlation(f1.col_profile, f2.col_profile))
    blocks = dice(f1.block_grid, f2.block_grid)
    aspect = min(f1.aspect, f2.aspect) / max(f1.aspect, f2.aspect) if f1.aspect and f2.aspect else 0.0
    return (0.35 * grid + 0.30 * prof + 0.35 * blocks) * aspect ** 2


def text_block_position_similarity(f1: PageFeatures, f2: PageFeatures) -> float:
    return dice(f1.block_grid, f2.block_grid)
