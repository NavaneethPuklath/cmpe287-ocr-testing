"""Shared plumbing for deterministic augmentations.

Every augmentation is a pure function ``(image, rng, severity) -> (image, params)``.
The same seed always yields byte-identical output, the source image is never
modified, and the parameters are written next to the output as JSON metadata.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

import numpy as np
from PIL import Image

AugmentFn = Callable[[Image.Image, np.random.Generator, float], tuple[Image.Image, dict]]


def derive_seed(*parts: object, salt: str = "cmpe287") -> int:
    """Stable 32-bit seed from arbitrary parts (independent of Python's hash randomisation)."""
    digest = hashlib.sha256("|".join([*map(str, parts), salt]).encode()).hexdigest()
    return int(digest[:8], 16)


def to_float(img: Image.Image) -> np.ndarray:
    return np.asarray(img.convert("RGB"), dtype=np.float32) / 255.0


def to_image(arr: np.ndarray, like: Image.Image | None = None) -> Image.Image:
    out = Image.fromarray((np.clip(arr, 0.0, 1.0) * 255.0 + 0.5).astype(np.uint8), "RGB")
    if like is not None and "dpi" in like.info:
        out.info["dpi"] = like.info["dpi"]
    return out


@dataclass
class AugmentationResult:
    image: Image.Image
    metadata: dict


def run_augmentation(fn: AugmentFn, condition: str, img: Image.Image, source_master_id: str,
                     seed: int, severity: float) -> AugmentationResult:
    if not 0.0 <= severity <= 1.0:
        raise ValueError("severity must be within [0, 1]")
    rng = np.random.default_rng(seed)
    out, params = fn(img.copy(), rng, severity)
    params = {"severity": round(float(severity), 4), **params}
    meta = {
        "source_master_id": source_master_id,
        "condition": condition,
        "random_seed": int(seed),
        "augmentation_parameters": _jsonable(params),
        "image_size_px": list(out.size),
    }
    return AugmentationResult(out, meta)


def save_result(result: AugmentationResult, out_path: Path, preview_from: Image.Image | None = None,
                preview_path: Path | None = None) -> Path:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    result.image.save(out_path, dpi=result.image.info.get("dpi", (150, 150)))
    meta_path = out_path.with_suffix(".json")
    meta_path.write_text(json.dumps(result.metadata, indent=2))
    if preview_from is not None and preview_path is not None:
        make_preview(preview_from, result.image, preview_path)
    return meta_path


def make_preview(before: Image.Image, after: Image.Image, path: Path, height: int = 600) -> Path:
    """Side-by-side before/after thumbnail."""
    def fit(im: Image.Image) -> Image.Image:
        w = int(im.width * height / im.height)
        return im.convert("RGB").resize((w, height), Image.LANCZOS)

    a, b = fit(before), fit(after)
    canvas = Image.new("RGB", (a.width + b.width + 20, height), "white")
    canvas.paste(a, (0, 0))
    canvas.paste(b, (a.width + 20, 0))
    path.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(path, quality=85)
    return path


def _jsonable(obj):
    if isinstance(obj, dict):
        return {k: _jsonable(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_jsonable(v) for v in obj]
    if isinstance(obj, (np.floating,)):
        return round(float(obj), 5)
    if isinstance(obj, float):
        return round(obj, 5)
    if isinstance(obj, (np.integer,)):
        return int(obj)
    return obj
