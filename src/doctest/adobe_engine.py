"""Adobe PDF Services as an OCR engine for the per-page document tests.

One call sequence per document (not per page), so it is light on the free-tier quota:
  upright page images -> one PDF -> Adobe OCR (searchable PDF) -> Adobe Extract (structured JSON).

* Word boxes come from the text layer of Adobe's OCR'd PDF (PyMuPDF ``get_text("words")``),
  scaled back to the pixels of the upright page image, so the layout / font-size checks work
  exactly as with Tesseract.
* Page text comes from Extract's reading-order elements (fallback: the OCR text layer).
* Font information from Extract (weight, italic, monospaced, size) is kept as *styled spans*,
  so bold / italic / code checks can verify the style itself, not just the text.
* Adobe reports no per-word confidence, so OCR-04 is N/A for Adobe runs.

Credentials stay on the backend (environment / .env); nothing here logs them.
"""
from __future__ import annotations

import json
import time
from pathlib import Path

import pymupdf

import os

from ..config import ADOBE_REQUIRED_FOR_TOKEN, adobe_credentials_present, get_settings
from ..ocr.adobe import AdobeOCRProvider
from ..ocr.tesseract import Word
from ..security import redact_secrets

ENGINES = ("scan_text", "tesseract", "adobe")
ENGINE_LABELS = {"scan_text": "Scanner app text layer (embedded OCR)", "tesseract": "Tesseract (local)",
                 "adobe": "Adobe PDF Services (OCR + Extract)"}


class AdobeUnavailable(RuntimeError):
    pass


def adobe_status() -> dict:
    get_settings()                       # loads .env into the environment
    ok = adobe_credentials_present()
    return {"configured": ok, "missing": [k for k in ADOBE_REQUIRED_FOR_TOKEN if not os.environ.get(k)]}


class UprightPdf:
    """Collects upright page images into one PDF as pages are analysed (JPEG keeps uploads small)."""

    def __init__(self, dpi: int = 300):
        self.doc = pymupdf.open()
        self.dpi = dpi
        self.sizes: list[tuple[int, int]] = []

    def add(self, img) -> None:
        import io

        rgb = img.convert("RGB")
        buf = io.BytesIO()
        rgb.save(buf, format="JPEG", quality=90)
        page = self.doc.new_page(width=rgb.width * 72.0 / self.dpi, height=rgb.height * 72.0 / self.dpi)
        page.insert_image(page.rect, stream=buf.getvalue())
        self.sizes.append(rgb.size)

    def save(self, path: Path) -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        self.doc.save(path, deflate=True)
        self.doc.close()
        return path


def _words_from_ocr_pdf(pdf_path: Path, sizes: list[tuple[int, int]]) -> list[list[Word]]:
    out: list[list[Word]] = []
    with pymupdf.open(pdf_path) as doc:
        for i, page in enumerate(doc):
            w_px, h_px = sizes[i] if i < len(sizes) else (page.rect.width, page.rect.height)
            sx, sy = w_px / page.rect.width, h_px / page.rect.height
            words = []
            for x0, y0, x1, y1, text, block, line, wno in page.get_text("words", sort=False):
                text = text.strip()
                if not text:
                    continue
                words.append(Word(text, -1.0, round(x0 * sx), round(y0 * sy), max(1, round((x1 - x0) * sx)),
                                  max(1, round((y1 - y0) * sy)), block + 1, 1, line + 1, wno + 1))
            out.append(words)
    return out


def _page_text_layer(pdf_path: Path) -> list[str]:
    with pymupdf.open(pdf_path) as doc:
        return [page.get_text("text") for page in doc]


def _walk(elements):
    for el in elements or []:
        yield el
        yield from _walk(el.get("Kids"))


def parse_extract_pages(data: dict, n_pages: int) -> tuple[list[str], list[list[dict]]]:
    """Reading-order text per page and styled spans per page from structuredData.json."""
    texts: list[list[str]] = [[] for _ in range(n_pages)]
    spans: list[list[dict]] = [[] for _ in range(n_pages)]
    for el in _walk(data.get("elements")):
        text = (el.get("Text") or "").strip()
        page = el.get("Page")
        if not text or page is None or not 0 <= int(page) < n_pages:
            continue
        page = int(page)
        texts[page].append(text)
        font = el.get("Font") or {}
        name = str(font.get("name") or font.get("family_name") or "")
        weight = font.get("weight") or 400
        spans[page].append({
            "text": text, "font": name, "size": el.get("TextSize"),
            "bold": (isinstance(weight, (int, float)) and weight >= 600) or "bold" in name.lower(),
            "italic": bool(font.get("italic")) or "italic" in name.lower() or "oblique" in name.lower(),
            "monospaced": bool(font.get("monospaced")) or any(k in name.lower() for k in ("mono", "courier", "consol")),
            "path": el.get("Path", ""),
        })
    return ["\n\n".join(t) for t in texts], spans


def read_document(upright: UprightPdf, work_dir: Path, language: str = "english",
                  provider: AdobeOCRProvider | None = None) -> dict:
    """Send all upright pages to Adobe once. Returns per-page words/text/spans, or raises AdobeUnavailable."""
    if provider is None:
        if not adobe_credentials_present():
            raise AdobeUnavailable("Adobe credentials are not configured (missing: "
                                   + ", ".join(adobe_status()["missing"]) + "); add them to .env and restart")
        s = get_settings()
        provider = AdobeOCRProvider(s.adobe, s.ocr.get("adobe_locale", {}))
    work_dir = Path(work_dir)
    n = len(upright.sizes)
    sizes = list(upright.sizes)
    pdf = upright.save(work_dir / "adobe_input.pdf")
    t0 = time.perf_counter()
    res = provider.process_document(str(pdf), language, work_dir=str(work_dir))
    total_ms = (time.perf_counter() - t0) * 1000
    if not res.ok:
        raise AdobeUnavailable("Adobe PDF Services failed: " + redact_secrets(res.error or "unknown error")[:240])
    ocr_pdf = Path(res.artifacts["ocr_pdf"])
    words = _words_from_ocr_pdf(ocr_pdf, sizes)
    texts = _page_text_layer(ocr_pdf)
    spans: list[list[dict]] = [[] for _ in range(n)]
    source = "ocr_pdf_text_layer"
    extract = res.artifacts.get("extract_json")
    if extract and Path(extract).exists():
        ex_texts, spans = parse_extract_pages(json.loads(Path(extract).read_text()), n)
        if any(t.strip() for t in ex_texts):
            texts = [ex or tl for ex, tl in zip(ex_texts, texts)]
            source = "extract_reading_order"
    pages = []
    for i in range(n):
        pages.append({"words": words[i] if i < len(words) else [], "text": texts[i] if i < len(texts) else "",
                      "spans": spans[i], "ms": round(total_ms / max(1, n))})
    return {"pages": pages, "text_source": source, "warnings": res.warnings,
            "api_status": res.api_status, "processing_ms": round(total_ms)}


def with_engine(A: dict, page: dict, engine: str = "adobe") -> dict:
    """Copy a Tesseract page analysis and swap in another engine's recognition (image-based signals stay)."""
    from .analysis import layout_stats

    out = dict(A)
    width = A["size_px"][0]
    out.update({"words": page["words"], "text": page["text"], "mean_confidence": None,
                "layout": layout_stats(page["words"], width), "styled_spans": page["spans"],
                "engine": engine, "engine_ms": page["ms"]})
    return out
