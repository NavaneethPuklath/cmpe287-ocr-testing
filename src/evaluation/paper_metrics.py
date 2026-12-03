"""OCR accuracy metrics of Shu, Miu, Chang, Gao and Liu (2024), "Computer Vision Intelligence Test Modeling and
Generation: A Case Study on Smart OCR" (arXiv:2410.03536), Section III.

* FCA  - Flex Character Accuracy (Clausner et al. 2020): reading-order independent character accuracy.
* SSA  - String Segment Accuracy: every string segment (text without spaces) becomes one symbol, then FCA.
* OSSA - Ordered String Segment Accuracy: the same symbols, scored with order-sensitive edit distance.
* TLA  - Text-Line Accuracy r / t: share of ground-truth lines found exactly in the OCR output.
* Accuracy by character class: letters, digits and special characters (other classes removed, then FCA).

All values are fractions (0-1), or None when the ground truth has nothing of that kind.
Same implementation as Group7_D3/score.py (the D3 test suite).
"""
from __future__ import annotations

import re
import unicodedata

from rapidfuzz import fuzz
from rapidfuzz.distance import Levenshtein

_DASHES = [("−", "-"), ("–", "-"), ("—", "-"), ("‘", "'"), ("’", "'"), ("“", '"'), ("”", '"')]


def _norm(s: str) -> str:
    s = unicodedata.normalize("NFKC", s)
    for a, b in _DASHES:
        s = s.replace(a, b)
    return re.sub(r"\s+", " ", s).strip()


def _lines(text: str) -> list[str]:
    return [l for l in (_norm(x) for x in unicodedata.normalize("NFKC", text or "").split("\n")) if l]


def _refine(g: str, rest: str, start: int, end: int, joiner: str) -> tuple[int, int]:
    clean = lambda a, b: rest[a:b].replace("\n", joiner).replace("\x00", "")
    k = max(3, len(g) // 4)
    best = Levenshtein.distance(g, clean(start, end))
    for _ in range(2):
        for s in range(max(0, start - k), min(end, start + k) + 1):
            d = Levenshtein.distance(g, clean(s, end))
            if d < best:
                best, start = d, s
        for e in range(max(start + 1, end - k), min(len(rest), end + k) + 1):
            d = Levenshtein.distance(g, clean(start, e))
            if d < best:
                best, end = d, e
    return start, end


def fca(gt_lines: list[str], ocr_lines: list[str], joiner: str = " ") -> float | None:
    """Each ground-truth line is matched to its best-fitting piece of the remaining OCR text (variable length) and
    scored with Levenshtein distance; matched text is removed; OCR text left at the end counts as insertions."""
    n = sum(len(g) for g in gt_lines)
    if n == 0:
        return None
    sep = "\n" if joiner == " " else "\x00"
    rest = "\n".join(ocr_lines) if joiner == " " else "".join(ocr_lines)
    errors = 0
    for g in sorted(gt_lines, key=len, reverse=True):
        if not rest.replace(sep, "").strip():
            errors += len(g)
            continue
        if len(g) >= len(rest):
            start, end = 0, len(rest)
        else:
            a = fuzz.partial_ratio_alignment(g, rest)
            if a is None:
                errors += len(g)
                continue
            start, end = _refine(g, rest, a.dest_start, a.dest_end, joiner)
        errors += Levenshtein.distance(g, rest[start:end].replace("\n", joiner).replace("\x00", ""))
        rest = rest[:start] + sep + rest[end:]
    errors += len(re.sub(r"[\s\x00]", "", rest))
    return max(0.0, 1 - errors / n)


def paper_metrics(ground_truth: str, ocr_text: str) -> dict:
    G, O = _lines(ground_truth), _lines(ocr_text)
    table: dict[str, str] = {}
    sym = lambda seg: table.setdefault(seg, chr(0xE000 + len(table)))
    gs = ["".join(sym(s) for s in l.split()) for l in G]
    os_ = ["".join(sym(s) for s in l.split()) for l in O]
    gseq, oseq = "".join(gs), "".join(os_)
    flat = " " + " ".join(O) + " "
    cls = lambda lines, keep: [x for x in ("".join(c for c in l if keep(c)) for l in lines) if x]
    out = {
        "flex_character_accuracy": fca(G, O),
        "string_segment_accuracy": fca(gs, os_, joiner=""),
        "ordered_string_segment_accuracy": max(0.0, 1 - Levenshtein.distance(oseq, gseq) / len(gseq)) if gseq else None,
        "text_line_accuracy": sum((" " + g + " ") in flat for g in G) / len(G) if G else None,
    }
    for name, keep in [("alphabet_accuracy", str.isalpha), ("digit_accuracy", str.isdigit),
                       ("special_character_accuracy", lambda c: not c.isalnum() and not c.isspace())]:
        out[name] = fca(cls(G, keep), cls(O, keep), joiner="")
    return {k: (round(v, 4) if v is not None else None) for k, v in out.items()}
