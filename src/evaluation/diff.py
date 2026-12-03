"""Word-level diff for the comparison view."""
from __future__ import annotations

import difflib

from .normalize import normalize_text


def word_diff(ground_truth: str, ocr_text: str, limit: int = 4000) -> list[dict]:
    """List of segments {op: equal|delete|insert|replace, gt: str, ocr: str}."""
    a = normalize_text(ground_truth, keep_newlines=False).split()[:limit]
    b = normalize_text(ocr_text, keep_newlines=False).split()[:limit]
    sm = difflib.SequenceMatcher(a=a, b=b, autojunk=False)
    out = []
    for op, i1, i2, j1, j2 in sm.get_opcodes():
        out.append({"op": op, "gt": " ".join(a[i1:i2]), "ocr": " ".join(b[j1:j2])})
    return out
