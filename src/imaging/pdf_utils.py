"""PDF / image conversion helpers (PyMuPDF + Pillow). Files are parsed as data only."""
from __future__ import annotations

import io
from dataclasses import dataclass
from pathlib import Path

import pymupdf
from PIL import Image, ImageSequence

DEFAULT_DPI = 150


@dataclass
class PageInfo:
    width_px: int
    height_px: int
    dpi: float


def image_dpi(img: Image.Image, default: float = DEFAULT_DPI) -> float:
    dpi = img.info.get("dpi")
    try:
        if dpi and float(dpi[0]) >= 50:
            return float(dpi[0])
    except (TypeError, ValueError, IndexError):
        pass
    return default


def load_image_pages(path: str | Path) -> list[Image.Image]:
    """Open an image (multi-page TIFF supported) and return RGB pages."""
    with Image.open(path) as im:
        pages = [frame.convert("RGB") for frame in ImageSequence.Iterator(im)]
        dpi = image_dpi(im)
    for p in pages:
        p.info["dpi"] = (dpi, dpi)
    return pages


def images_to_pdf(pages: list[Image.Image], out_path: str | Path, dpi: float | None = None) -> Path:
    """Write images losslessly into a PDF, one page per image, preserving physical size."""
    out_path = Path(out_path)
    doc = pymupdf.open()
    for img in pages:
        d = dpi or image_dpi(img)
        w_pt, h_pt = img.width * 72.0 / d, img.height * 72.0 / d
        page = doc.new_page(width=w_pt, height=h_pt)
        buf = io.BytesIO()
        img.convert("RGB").save(buf, format="PNG")
        page.insert_image(page.rect, stream=buf.getvalue())
    out_path.parent.mkdir(parents=True, exist_ok=True)
    doc.save(out_path, deflate=True)
    doc.close()
    return out_path


def image_file_to_pdf(src: str | Path, out_path: str | Path) -> Path:
    return images_to_pdf(load_image_pages(src), out_path)


def pdf_page_count(path: str | Path) -> int:
    with pymupdf.open(path) as doc:
        return doc.page_count


def render_pdf_pages(path: str | Path, dpi: int = DEFAULT_DPI, max_pages: int | None = None) -> list[Image.Image]:
    images = []
    with pymupdf.open(path) as doc:
        for i, page in enumerate(doc):
            if max_pages is not None and i >= max_pages:
                break
            pix = page.get_pixmap(dpi=dpi, colorspace=pymupdf.csRGB, alpha=False)
            img = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
            img.info["dpi"] = (dpi, dpi)
            images.append(img)
    return images


def pdf_text(path: str | Path) -> str:
    """Text layer of a PDF (e.g. Adobe's searchable OCR output)."""
    parts = []
    with pymupdf.open(path) as doc:
        for page in doc:
            parts.append(page.get_text("text"))
    return "\n".join(parts)


def pdf_text_blocks(path: str | Path) -> list[dict]:
    """Text blocks with bounding boxes (PDF points) in the PDF's stored order."""
    blocks = []
    with pymupdf.open(path) as doc:
        for pno, page in enumerate(doc):
            for b in page.get_text("blocks"):
                x0, y0, x1, y1, text, _bno, btype = b[:7]
                if btype == 0 and text.strip():
                    blocks.append({"page": pno + 1, "bbox": [x0, y0, x1, y1], "text": text.strip(),
                                   "page_size": [page.rect.width, page.rect.height]})
    return blocks


def load_document_pages(path: str | Path, max_pages: int | None = None) -> list[Image.Image]:
    """Return page images for a PDF or an image file."""
    path = Path(path)
    if path.suffix.lower() == ".pdf":
        return render_pdf_pages(path, max_pages=max_pages)
    pages = load_image_pages(path)
    return pages[:max_pages] if max_pages else pages
