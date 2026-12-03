"""MockOCRProvider - lets the whole system run without Adobe credentials.

It is NOT an OCR engine. It simulates one:

1. Measures the page's real image quality (blur, darkness, contrast, noise, skew)
   from the pixels and turns it into a degradation score in [0, 1].
2. Looks up a *transcript* for the document: the ground truth of the document the
   scan was generated from (known for dataset / generated test files). Unknown
   uploads have no transcript, so the mock returns an error instead of inventing text.
3. Corrupts the transcript with deterministic, OCR-like character errors whose rate
   grows with the measured degradation (seeded by the file hash).
4. Pages with almost no ink return empty text.

Every result is labelled ``MOCK_MODE``. Because the transcript comes from the true
source document, text-based matching in mock mode is optimistic; the coverage
report therefore also shows matching accuracy without the text signal.
"""
from __future__ import annotations

import hashlib
import time
from typing import Callable

import numpy as np

from ..imaging.pdf_utils import render_pdf_pages
from ..imaging.quality import assess
from .base import OCRProvider, OCRResult

# Visually confusable substitutions typical for OCR engines.
CONFUSIONS = {
    "0": "O", "O": "0", "o": "0", "1": "l", "l": "1", "I": "1", "5": "S", "S": "5", "8": "B", "B": "8",
    "6": "b", "b": "6", "2": "Z", "Z": "2", "e": "c", "c": "e", "a": "o", "n": "h", "h": "n", "u": "v",
    "m": "rn", "rn": "m", "g": "q", "q": "g", ".": ",", ",": ".", "/": "l", "-": "~",
}
DEVANAGARI_CONFUSIONS = {"ि": "ी", "ी": "ि", "ु": "ू", "ू": "ु", "े": "ै", "ै": "े", "ब": "व", "व": "ब",
                         "भ": "म", "म": "भ", "घ": "ध", "ध": "घ", "ा": "", "ं": ""}

TranscriptResolver = Callable[[str], "dict | None"]


def corrupt_text(text: str, rate: float, rng: np.random.Generator) -> str:
    if rate <= 0 or not text:
        return text
    out = []
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        if ch in "\n":
            out.append(ch)
            i += 1
            continue
        r = rng.random()
        if r >= rate:
            out.append(ch)
            i += 1
            continue
        kind = rng.random()
        pair = text[i:i + 2]
        if ch == " ":
            if kind < 0.5:
                pass                        # words merged
            else:
                out.append(ch)
        elif pair in CONFUSIONS and kind < 0.3:
            out.append(CONFUSIONS[pair])
            i += 2
            continue
        elif kind < 0.6 and (ch in CONFUSIONS or ch in DEVANAGARI_CONFUSIONS):
            out.append(CONFUSIONS.get(ch, DEVANAGARI_CONFUSIONS.get(ch, ch)))
        elif kind < 0.8:
            pass                            # dropped character
        elif kind < 0.9:
            out.append(ch)
            out.append(rng.choice(list(".,'il")))   # spurious mark
        else:
            out.append(ch.swapcase() if ch.isalpha() else ch)
        i += 1
    return "".join(out)


class MockOCRProvider(OCRProvider):
    name = "mock"
    mode = "MOCK_MODE"

    def __init__(self, resolver: TranscriptResolver, cfg: dict):
        self.resolver = resolver
        self.cfg = cfg

    def error_rate(self, degradation: float, script: str | None) -> float:
        rate = self.cfg.get("base_cer", 0.002) + self.cfg.get("scale", 0.18) * degradation ** self.cfg.get("exponent", 2.0)
        if script and script.lower() != "latin":
            rate *= self.cfg.get("script_penalty", 1.6)
        return float(min(rate, 0.9))

    def process_document(self, file_path: str, language: str, work_dir: str | None = None) -> OCRResult:
        t0 = time.perf_counter()
        res = OCRResult(provider=self.name, mode=self.mode, ok=True, language_requested=language,
                        locale_used=language, text_source="mock_simulation")
        res.warnings.append("MOCK_MODE: text is simulated from ground truth, not produced by Adobe OCR")
        pages = render_pdf_pages(file_path, max_pages=20)
        res.page_count = len(pages)
        if not pages:
            res.ok, res.error = False, "document has no pages"
            return res
        q = assess(pages[0])
        res.details["quality"] = q.to_dict()
        res.api_status.append({"step": "mock_ocr", "http_status": None, "ok": True})
        if q.ink_ratio < self.cfg.get("blank_ink_ratio", 0.002):
            res.details["reason"] = "page is (nearly) blank"
            res.processing_time_ms = round((time.perf_counter() - t0) * 1000, 1)
            return res
        transcript = self.resolver(file_path)
        if not transcript:
            res.ok = False
            res.error = ("Mock OCR has no transcript for this unknown document; configure Adobe credentials "
                         "to recognise real uploads")
            res.processing_time_ms = round((time.perf_counter() - t0) * 1000, 1)
            return res
        # seed from page pixels, not file bytes: PDF writers embed random document IDs
        seed = int(hashlib.sha256(np.asarray(pages[0]).tobytes()).hexdigest()[:8], 16)
        rng = np.random.default_rng(seed)
        rate = self.error_rate(q.degradation, transcript.get("script"))
        res.details.update({"simulated_char_error_rate": round(rate, 4), "seed": seed,
                            "degradation": q.degradation})
        layout = transcript.get("layout_metadata") or {}
        blocks = sorted(layout.get("blocks", []), key=lambda b: b.get("reading_order", b.get("order", 0)))
        if transcript.get("gt_coverage") == "full_page" and blocks:
            for b in blocks:
                res.blocks.append({"page": 1, "bbox": b.get("bbox_px"), "text": corrupt_text(b["text"], rate, rng)})
            res.text = "\n\n".join(b["text"] for b in res.blocks)
        else:
            res.text = corrupt_text(transcript.get("ground_truth_text", ""), rate, rng)
            res.blocks = [{"page": 1, "bbox": None, "text": res.text}]
        for t in layout.get("tables", []):
            res.tables.append([[corrupt_text(c, rate, rng) for c in row] for row in t.get("rows", [])])
        res.processing_time_ms = round((time.perf_counter() - t0) * 1000, 1)
        return res
