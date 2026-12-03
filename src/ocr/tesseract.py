"""Tesseract OCR (local, open source) via its command-line interface.

* ``detect_orientation`` uses Tesseract OSD (``--psm 0``) to find 0/90/180/270 rotation.
* ``ocr_words`` returns word boxes, confidences and block/paragraph/line structure (TSV).
* ``TesseractOCRProvider`` plugs into the generic OCRProvider interface.

Nothing is sent over the network.
"""
from __future__ import annotations

import csv
import io
import os
import re
import shutil
import subprocess
import tempfile
import time
from dataclasses import asdict, dataclass
from pathlib import Path

from PIL import Image

from .base import OCRProvider, OCRResult

TESSERACT_LANGS = {"english": "eng", "en": "eng", "hindi": "hin", "hi": "hin", "marathi": "mar", "mr": "mar",
                   "bengali": "ben", "bn": "ben"}


def tesseract_path() -> str | None:
    return shutil.which("tesseract") or next(
        (p for p in ("/opt/homebrew/bin/tesseract", "/usr/local/bin/tesseract", "/usr/bin/tesseract")
         if Path(p).exists()), None)


def available() -> bool:
    return tesseract_path() is not None


def installed_languages() -> list[str]:
    exe = tesseract_path()
    if not exe:
        return []
    out = subprocess.run([exe, "--list-langs"], capture_output=True, text=True, timeout=30).stdout
    return [line.strip() for line in out.splitlines()[1:] if line.strip()]


def version() -> str | None:
    exe = tesseract_path()
    if not exe:
        return None
    out = subprocess.run([exe, "--version"], capture_output=True, text=True, timeout=30)
    return (out.stdout or out.stderr).splitlines()[0].strip()


@dataclass
class Word:
    text: str
    conf: float
    left: int
    top: int
    width: int
    height: int
    block: int
    par: int
    line: int
    word_num: int

    def to_dict(self) -> dict:
        return asdict(self)


# Seconds one Tesseract call may take. Slow hosts (a fraction of a CPU) need more:
# OCRTEST_TESSERACT_TIMEOUT_SCALE scales every call's limit (default 1.0 = 180 s for OCR, 60 s for orientation).
TIMEOUT_SCALE = float(os.environ.get("OCRTEST_TESSERACT_TIMEOUT_SCALE", "1"))


def _run(img: Image.Image, args: list[str], timeout: int = 180) -> subprocess.CompletedProcess:
    exe = tesseract_path()
    if not exe:
        raise RuntimeError("Tesseract is not installed (brew install tesseract)")
    with tempfile.TemporaryDirectory() as d:
        src = Path(d) / "page.png"
        img.convert("RGB").save(src, dpi=img.info.get("dpi", (300, 300)))
        return subprocess.run([exe, str(src), "stdout", *args], capture_output=True, text=True,
                              timeout=timeout * TIMEOUT_SCALE)


def detect_orientation(img: Image.Image) -> dict:
    """Rotation (clockwise degrees needed to make the page upright) and confidence."""
    small = img.copy()
    small.thumbnail((2000, 2000))
    res = _run(small, ["--psm", "0", "-l", "osd"], timeout=60)
    out = res.stdout + res.stderr
    rot = re.search(r"Rotate:\s*(\d+)", out)
    conf = re.search(r"Orientation confidence:\s*([\d.]+)", out)
    script = re.search(r"Script:\s*(\w+)", out)
    if not rot:
        return {"rotate": 0, "confidence": 0.0, "script": None, "ok": False, "message": out.strip()[-200:]}
    return {"rotate": int(rot.group(1)), "confidence": float(conf.group(1)) if conf else 0.0,
            "script": script.group(1) if script else None, "ok": True}


def ocr_words(img: Image.Image, lang: str = "eng", psm: int = 3) -> tuple[list[Word], str]:
    """Run OCR and return (words, text). Text keeps line and paragraph breaks."""
    res = _run(img, ["-l", lang, "--psm", str(psm), "tsv"])
    if res.returncode != 0:
        raise RuntimeError(f"tesseract failed: {res.stderr.strip()[:200]}")
    words: list[Word] = []
    reader = csv.DictReader(io.StringIO(res.stdout), delimiter="\t", quoting=csv.QUOTE_NONE)
    for row in reader:
        try:
            if row.get("level") != "5":
                continue
            text = (row.get("text") or "").strip()
            conf = float(row.get("conf") or -1)
            if not text or conf < 0:
                continue
            words.append(Word(text, conf, int(row["left"]), int(row["top"]), int(row["width"]), int(row["height"]),
                              int(row["block_num"]), int(row["par_num"]), int(row["line_num"]), int(row["word_num"])))
        except (KeyError, ValueError, TypeError):
            continue
    return words, words_to_text(words)


def words_to_text(words: list[Word]) -> str:
    """Rebuild text: words on a line joined by spaces, lines by newlines, paragraphs by blank lines."""
    out: list[str] = []
    last_par = last_line = None
    for w in words:
        par, line = (w.block, w.par), (w.block, w.par, w.line)
        if last_line is None:
            out.append(w.text)
        elif par != last_par:
            out.append("\n\n" + w.text)
        elif line != last_line:
            out.append("\n" + w.text)
        else:
            out.append(" " + w.text)
        last_par, last_line = par, line
    return "".join(out)


def rotate_upright(img: Image.Image, rotate_cw: int) -> Image.Image:
    if rotate_cw % 360 == 0:
        return img
    out = img.rotate(-rotate_cw, expand=True, fillcolor=(255, 255, 255))   # PIL rotates counter-clockwise
    out.info["dpi"] = img.info.get("dpi", (300, 300))
    return out


class TesseractOCRProvider(OCRProvider):
    name = "tesseract"
    mode = "TESSERACT"

    def __init__(self, dpi: int = 300):
        self.dpi = dpi

    def process_document(self, file_path: str, language: str, work_dir: str | None = None) -> OCRResult:
        from ..imaging.pdf_utils import render_pdf_pages

        t0 = time.perf_counter()
        lang = TESSERACT_LANGS.get((language or "english").lower(), "eng")
        res = OCRResult(provider=self.name, mode=self.mode, ok=False, language_requested=language, locale_used=lang,
                        text_source="tesseract_lstm")
        if lang not in installed_languages():
            res.warnings.append(f"Tesseract language '{lang}' not installed; used eng")
            lang = "eng"
        try:
            texts = []
            for i, page in enumerate(render_pdf_pages(file_path, dpi=self.dpi)):
                osd = detect_orientation(page)
                page = rotate_upright(page, osd["rotate"]) if osd["ok"] and osd["confidence"] >= 2 else page
                words, text = ocr_words(page, lang)
                texts.append(text)
                res.blocks.extend({"page": i + 1, "bbox": [w.left, w.top, w.left + w.width, w.top + w.height],
                                   "text": w.text, "conf": w.conf} for w in words)
                res.api_status.append({"step": f"page_{i + 1}", "http_status": None, "ok": True,
                                       "rotation": osd["rotate"]})
            res.page_count = len(texts)
            res.text = "\n\n".join(texts)
            res.ok = True
        except (RuntimeError, subprocess.TimeoutExpired) as e:
            res.error = str(e)[:300]
        res.processing_time_ms = round((time.perf_counter() - t0) * 1000, 1)
        return res
