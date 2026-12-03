"""Page analysis shared by master and test pages: orientation, OCR words, layout
statistics (columns, paragraphs, lines, text heights), QR codes, image quality."""
from __future__ import annotations

import re
import statistics as st
import time
import unicodedata

import cv2
import numpy as np
from PIL import Image

from ..imaging.features import extract_features
from ..imaging.quality import assess
from ..ocr.tesseract import Word, detect_orientation, ocr_words, rotate_upright


def mean_conf(words: list[Word]) -> float:
    return round(float(np.mean([w.conf for w in words])), 2) if words else 0.0


def orient_and_ocr(img: Image.Image, lang: str = "eng") -> dict:
    """Detect orientation with OSD; when OSD is unsure, OCR both candidates and keep the better one."""
    t0 = time.perf_counter()
    osd = detect_orientation(img)
    # confident OSD: trust it; otherwise try all four orientations and keep the best-reading one
    candidates = [osd["rotate"]] if osd["ok"] and osd["confidence"] >= 5 else [0, 90, 180, 270]
    tried = {}
    for rot in candidates:
        up = rotate_upright(img, rot)
        words, text = ocr_words(up, lang)
        score = mean_conf(words) * min(1.0, len(words) / 50)
        # upright text gives wide, short word boxes; text read sideways gives tall, narrow ones
        shapes = [w.width / max(1, w.height) for w in words if len(w.text) >= 4]
        horiz = float(np.median(shapes)) if shapes else 0.0
        tried[rot] = {"rotation": rot, "image": up, "words": words, "text": text, "score": score,
                      "horizontal_ratio": horiz}
    upright = {k: v for k, v in tried.items() if v["horizontal_ratio"] >= 1.2} or tried
    tried = upright
    top = max(tried.values(), key=lambda t: t["score"])
    # Tesseract can read sideways text lines almost as well as upright ones, so a wrong orientation may
    # score close to the right one. Keep the page as scanned (or OSD's suggestion) unless another
    # orientation reads clearly (>10%) better.
    best = top
    for pref in (0, osd["rotate"]):
        if pref in tried and tried[pref]["score"] >= 0.9 * top["score"]:
            best = tried[pref]
            break
    best = dict(best)
    best.update({"osd": osd, "orientation_candidates": candidates,
                 "orientation_scores": {str(k): round(v["score"], 1) for k, v in tried.items()},
                 "ocr_ms": round((time.perf_counter() - t0) * 1000)})
    return best


def deskew_residual(img: Image.Image) -> float:
    return float(assess(img).skew_deg)


def line_groups(words: list[Word]) -> list[list[Word]]:
    lines: dict[tuple, list[Word]] = {}
    for w in words:
        lines.setdefault((w.block, w.par, w.line), []).append(w)
    return list(lines.values())


def layout_stats(words: list[Word], width: int) -> dict:
    lines = line_groups(words)
    heights = [w.height for w in words if len(w.text) >= 3 and w.text.isalpha()]
    body = st.median(heights) if heights else 0
    paragraphs = {(w.block, w.par) for w in words}
    # columns: cluster line start positions; a column needs >= 12% of the lines
    starts = sorted(min(w.left for w in ln) / max(1, width) for ln in lines if len(ln) >= 3)
    clusters: list[list[float]] = []
    for x in starts:
        if clusters and x - clusters[-1][-1] < 0.12:
            clusters[-1].append(x)
        else:
            clusters.append([x])
    cols = [c for c in clusters if len(c) >= max(3, 0.12 * len(starts))]
    return {"words": len(words), "lines": len(lines), "paragraphs": len(paragraphs),
            "body_text_height_px": round(float(body), 1), "columns": max(1, len(cols)),
            "column_starts": [round(float(np.median(c)), 3) for c in cols]}


def decode_qr(img: Image.Image) -> list[str]:
    arr = cv2.cvtColor(np.asarray(img.convert("RGB")), cv2.COLOR_RGB2BGR)
    det = cv2.QRCodeDetector()
    out = []
    for scale in (1.0, 0.6, 0.35):
        a = arr if scale == 1.0 else cv2.resize(arr, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
        try:
            ok, decoded, _pts, _ = det.detectAndDecodeMulti(a)
        except cv2.error:
            ok, decoded = False, []
        if ok:
            out.extend(d for d in decoded if d)
        if out:
            break
    return sorted(set(out))


def deformation_index(img: Image.Image) -> float:
    """Crumple / fold strength: energy of the low-frequency illumination field (creases and
    shadows), independent of the printed text."""
    g = np.asarray(img.convert("L").resize((400, int(400 * img.height / img.width))), dtype=np.float32) / 255.0
    bg = cv2.dilate(g, np.ones((9, 9), np.uint8))          # remove text strokes
    bg = cv2.GaussianBlur(bg, (0, 0), 3)
    lap = cv2.Laplacian(bg, cv2.CV_32F, ksize=3)
    return round(float(np.abs(lap).mean() * 1000), 3)


def analyse_page(img: Image.Image, lang: str = "eng") -> dict:
    t0 = time.perf_counter()
    o = orient_and_ocr(img, lang)
    up = o["image"]
    q = assess(up)
    res = {
        "image": up,
        "rotation_applied": o["rotation"], "osd": o["osd"], "orientation_candidates": o["orientation_candidates"],
        "words": o["words"], "text": o["text"], "mean_confidence": mean_conf(o["words"]),
        "layout": layout_stats(o["words"], up.width),
        "quality": q.to_dict(), "qr": decode_qr(up), "deformation": deformation_index(up),
        "features": extract_features(up), "size_px": list(up.size), "ocr_ms": o["ocr_ms"],
    }
    res["analysis_ms"] = round((time.perf_counter() - t0) * 1000)
    return res


# --------------------------------------------------------------------------- text preparation

def nfkc(text: str) -> str:
    return unicodedata.normalize("NFKC", text or "")


def dehyphenate(text: str, vocab: set[str]) -> tuple[str, list[str]]:
    """Rejoin words split by a line-end hyphen. Keep the hyphen when the hyphenated form is
    itself a ground-truth word (e.g. 'matching-parity')."""
    joined = []

    def fix(m: re.Match) -> str:
        a, b = m.group(1), m.group(2)
        if f"{a}-{b}".lower() in vocab:
            return f"{a}-{b}"
        joined.append(a + b)
        return a + b

    out = re.sub(r"(\w+)-[ \t]*\n[ \t]*(\w+)", fix, text)
    return out, joined


def vocab_of(text: str) -> set[str]:
    return {t.lower().strip(".,;:()[]\"'“”‘’") for t in nfkc(text).split()}
