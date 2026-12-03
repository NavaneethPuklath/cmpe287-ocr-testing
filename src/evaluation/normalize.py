"""Text normalisation for OCR comparison.

Rules (applied in order):
  1. Unicode NFC (keeps Devanagari matras / conjuncts composed consistently)
  2. unify line breaks (CRLF/CR -> LF); optionally keep them
  3. map typographic quotes/dashes/spaces to ASCII equivalents
  4. lowercase (casefold) - affects Latin only; Devanagari has no case
  5. strip punctuation at token edges, but keep it *inside* tokens so numbers,
     dates and currency survive: "$1,234.56", "12/31/2025", "₹ 500.00", "APT-3B"
  6. collapse whitespace
Raw text is always kept separately by the caller.
"""
from __future__ import annotations

import re
import unicodedata

_TRANSLATE = str.maketrans({
    "‘": "'", "’": "'", "‚": "'", "‛": "'",
    "“": '"', "”": '"', "„": '"',
    "–": "-", "—": "-", "−": "-", "‐": "-", "‑": "-",
    " ": " ", " ": " ", " ": " ", "​": "",
    "ﬁ": "fi", "ﬂ": "fl",
})
CURRENCY = set("$₹€£¥%")
_WS = re.compile(r"[ \t\f\v]+")


def _is_punct(ch: str) -> bool:
    return unicodedata.category(ch).startswith("P") or unicodedata.category(ch) in ("Sk", "Sm") and ch not in CURRENCY


def strip_token(tok: str) -> str:
    """Remove leading/trailing punctuation, keeping currency symbols and %."""
    start, end = 0, len(tok)
    while start < end and _is_punct(tok[start]) and tok[start] not in CURRENCY:
        start += 1
    while end > start and _is_punct(tok[end - 1]) and tok[end - 1] not in CURRENCY:
        end -= 1
    return tok[start:end]


def normalize_text(text: str | None, lowercase: bool = True, strip_punct: bool = True,
                   keep_newlines: bool = False) -> str:
    if not text:
        return ""
    t = unicodedata.normalize("NFC", text)
    t = t.replace("\r\n", "\n").replace("\r", "\n").translate(_TRANSLATE)
    if lowercase:
        t = t.casefold()
    lines = []
    for line in t.split("\n"):
        toks = [strip_token(x) if strip_punct else x for x in _WS.sub(" ", line).split(" ")]
        toks = [x for x in toks if x]
        if toks:
            lines.append(" ".join(toks))
    return ("\n" if keep_newlines else " ").join(lines)


def tokenize(text: str) -> list[str]:
    return normalize_text(text).split()


def compact(text: str) -> str:
    """Normalised text with all whitespace removed (used for comb fields)."""
    return normalize_text(text).replace(" ", "")
