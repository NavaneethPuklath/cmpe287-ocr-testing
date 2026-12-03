"""The scanner app's own OCR: the invisible text layer a scanning app (e.g. Adobe Scan with text
recognition on) embeds in the PDF it produces.

Testing this layer measures the app itself, with no cloud API and no re-OCR. Word boxes are
taken from the PDF and mapped into the pixels of the upright page image (the page is rendered at
the run's DPI and may have been rotated upright), so layout and font-size checks work as for the
other engines. Text-layer fonts are generic invisible fonts, so bold/italic are checked by text
only, and there is no per-word confidence (OCR-04 is N/A).
"""
from __future__ import annotations

import io

import pymupdf

from ..ocr.tesseract import Word

RENDER_DPI = 300


def inspect(data: bytes, ext: str) -> dict:
    """Does the file carry a text layer, and which app produced it?"""
    if ext != "pdf":
        return {"words": 0, "pages_with_text": 0, "producer": None}
    with pymupdf.open(stream=data, filetype="pdf") as doc:
        counts = [len(p.get_text("words")) for p in doc]
        meta = doc.metadata or {}
    return {"words": sum(counts), "pages_with_text": sum(1 for c in counts if c), "pages": len(counts),
            "producer": (meta.get("producer") or meta.get("creator") or "").strip() or None}


def read_pages(pdf_bytes: bytes, dpi: int = RENDER_DPI) -> list[dict]:
    """Per page: words in rendered-pixel coordinates (before any upright rotation) and text."""
    out = []
    scale = dpi / 72.0
    with pymupdf.open(stream=io.BytesIO(pdf_bytes).getvalue(), filetype="pdf") as doc:
        for page in doc:
            words = []
            rot = page.rotation_matrix              # extracted coordinates are for the unrotated page
            for x0, y0, x1, y1, text, block, line, wno in page.get_text("words", sort=False):
                text = text.strip()
                if text:
                    if page.rotation:
                        r = pymupdf.Rect(x0, y0, x1, y1) * rot
                        x0, y0, x1, y1 = r.x0, r.y0, r.x1, r.y1
                    words.append((text, x0 * scale, y0 * scale, (x1 - x0) * scale, (y1 - y0) * scale,
                                  block + 1, line + 1, wno + 1))
            out.append({"words": words, "text": page.get_text("text", sort=False).strip(),
                        "size": (round(page.rect.width * scale), round(page.rect.height * scale))})
    return out


def rotate_box(x: float, y: float, w: float, h: float, size: tuple[int, int], rotate_cw: int):
    """Map a box in an image of ``size`` into the image rotated clockwise by ``rotate_cw``."""
    W, H = size
    r = rotate_cw % 360
    if r == 90:
        return H - (y + h), x, h, w
    if r == 180:
        return W - (x + w), H - (y + h), w, h
    if r == 270:
        return y, W - (x + w), h, w
    return x, y, w, h


def page_for_engine(page: dict, rotation_applied: int, t_ms: float = 0.0) -> dict:
    words = []
    for text, x, y, w, h, block, line, wno in page["words"]:
        nx, ny, nw, nh = rotate_box(x, y, w, h, page["size"], rotation_applied)
        words.append(Word(text, -1.0, round(nx), round(ny), max(1, round(nw)), max(1, round(nh)), block, 1, line, wno))
    return {"words": words, "text": page["text"], "spans": None, "ms": round(t_ms)}
