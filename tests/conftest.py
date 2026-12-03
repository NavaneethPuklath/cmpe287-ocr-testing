"""Shared fixtures. Every test runs against an isolated storage/data directory and the
mock OCR provider, so the suite never touches real data or Adobe."""
from __future__ import annotations

import io
import os
import sys
from pathlib import Path

import pytest
from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _reset_caches():
    from src import db
    from src.config import reset_settings_cache
    from src.services import pipeline, scans

    reset_settings_cache()
    db.reset_connections()
    pipeline.reset_provider_cache()
    scans.known_file_index.cache_clear()


@pytest.fixture()
def isolated(tmp_path, monkeypatch):
    """Point storage/data/reports at tmp dirs and force mock OCR."""
    monkeypatch.setenv("OCRTEST_STORAGE_DIR", str(tmp_path / "storage"))
    monkeypatch.setenv("OCRTEST_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("OCRTEST_REPORTS_DIR", str(tmp_path / "reports"))
    monkeypatch.setenv("OCR_PROVIDER", "mock")
    monkeypatch.setenv("OCRTEST_SKIP_DOTENV", "1")
    for k in ("ADOBE_CLIENT_ID", "ADOBE_CLIENT_SECRET"):
        monkeypatch.delenv(k, raising=False)
    _reset_caches()
    yield tmp_path
    _reset_caches()


def text_page(lines: list[str], size=(850, 1100), seed_shift: int = 0) -> Image.Image:
    """Simple synthetic document image for unit tests."""
    img = Image.new("RGB", size, "white")
    d = ImageDraw.Draw(img)
    try:
        font = ImageFont.load_default(size=22)
    except TypeError:  # very old Pillow
        font = ImageFont.load_default()
    y = 60 + seed_shift
    for line in lines:
        d.text((60, y), line, fill="black", font=font)
        y += 40
    img.info["dpi"] = (150, 150)
    return img


def png_bytes(img: Image.Image) -> bytes:
    buf = io.BytesIO()
    img.save(buf, format="PNG", dpi=(150, 150))
    return buf.getvalue()


@pytest.fixture()
def prepared_data(isolated):
    """Small prepared data tree: 3 synthetic masters (+2 scans each) and a manifest."""
    sys.path.insert(0, str(ROOT / "scripts"))
    from src.augmentation import AUGMENTATIONS, derive_seed, run_augmentation
    from src.config import get_settings
    from src.dataset.manifest import build_manifest
    from src.synthetic.generator import bank_letter, handout, hindi_english, write_master

    s = get_settings()
    data = s.data_dir
    for spec in (handout(0), bank_letter(0), hindi_english(0)):
        write_master(spec, data / "masters" / spec.master_id)
        clean = Image.open(data / "masters" / spec.master_id / "clean.png").convert("RGB")
        for cond in ("skew", "wrinkled"):
            res = run_augmentation(AUGMENTATIONS[cond], cond, clean, spec.master_id,
                                   derive_seed(spec.master_id, cond), 0.6)
            res.metadata["origin"] = "augmentation"
            out = data / "scanned" / spec.master_id / f"{cond}.png"
            out.parent.mkdir(parents=True, exist_ok=True)
            res.image.save(out, dpi=(150, 150))
            out.with_suffix(".json").write_text(__import__("json").dumps(res.metadata))
    build_manifest(data, s.root, data / "manifest.csv")
    _reset_caches()
    os.environ.setdefault("OCR_PROVIDER", "mock")
    return data
