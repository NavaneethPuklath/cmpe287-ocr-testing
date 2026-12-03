"""Content-element extraction from ground-truth text: dates, times/durations, URLs,
emails, numbers with units, identifiers/versions, symbols, citations, acronyms,
code-like tokens, accented words and line-break hyphenation candidates."""
from __future__ import annotations

import re
import unicodedata

MONTHS = r"(?:January|February|March|April|May|June|July|August|September|October|November|December|Jan|Feb|Mar|Apr|Jun|Jul|Aug|Sep|Sept|Oct|Nov|Dec)"

PATTERNS = {
    "dates": [
        rf"\b{MONTHS}\.?\s+\d{{1,2}},?\s+\d{{4}}\b",          # July 4, 2026
        rf"\b\d{{1,2}}\s+{MONTHS}\.?\s+\d{{4}}\b",            # 4 July 2026
        rf"\b{MONTHS}\s+\d{{4}}\b",                           # July 2026
        r"\b\d{1,2}[/.-]\d{1,2}[/.-]\d{2,4}\b",                # 12/31/2025
        r"\b\d{4}-\d{2}-\d{2}\b",                              # 2025-12-31
        r"\b(?:19|20)\d{2}\s*[–-]\s*(?:19|20)\d{2}\b",         # 1985–2017
        r"(?<![\d.,-])(?:19|20)\d{2}(?![\d]|,\d)",                 # bare year 2026
    ],
    "times": [
        r"\b\d{1,2}:\d{2}(?::\d{2})?\s*(?:[AaPp]\.?[Mm]\.?)?\b",
        r"\b\d+(?:[.,]\d+)?(?:\s*[–-]\s*\d+(?:[.,]\d+)?)?\s*(?:ms|milliseconds?|seconds?|secs?|minutes?|mins?|hours?|hrs?|days?|weeks?|months?|years?)\b",
    ],
    "urls": [r"\b(?:https?://)?(?:www\.)?[a-z0-9-]+(?:\.[a-z0-9-]+)*\.(?:com|org|net|edu|gov|io|ai|co|in|uk)(?:/[\w./-]*)?"],
    "emails": [r"\b[\w.+-]+@[\w-]+(?:\.[\w-]+)+\b"],
    "identifiers": [
        r"\b\d{4}-\d{4}-\d{4}-\d{3}[\dX]\b",                  # ORCID
        r"\bv\d+(?:\.\d+){1,3}\b",                             # versions
        r"\b[A-Z]{2,}-\d{2,}\b",                               # SHA-256, ISO-9001
        r"\b(?:ISBN|DOI|ID)[:\s]*[\w./-]+",
    ],
    "numbers": [
        r"(?<![\w.])[$₹€£]?\d{1,3}(?:,\d{3})+(?:\.\d+)?(?![\w])",   # 20,030 / $1,234.56
        r"(?<![\w.])\d+\.\d+(?![\w.])",                             # 0.155, 1.049
        r"(?<![\w.])\d+\s?(?:GB|MB|TB|KB|B|%|ms|tests|teams|units|pass)\b",  # 128 GB, 477 tests
        r"(?<![\w.-])\d+(?![\w.,-])",                                # bare integers
    ],
    "citations": [r"\[\d+(?:[,–-]\s*\d+)*\]"],
}

SYMBOLS = "|&→↔≤≥≈×÷±∞–—…“”‘’•@#%$₹€£[]()/"


def _uniq(items):
    seen, out = set(), []
    for x in items:
        x = x.strip()
        if x and x not in seen:
            seen.add(x)
            out.append(x)
    return out


def extract(text: str) -> dict[str, list[str]]:
    found: dict[str, list[str]] = {}
    taken: list[tuple[int, int]] = []
    order = ["emails", "urls", "identifiers", "dates", "times", "citations", "numbers"]
    for kind in order:
        vals = []
        for pat in PATTERNS[kind]:
            for m in re.finditer(pat, text, flags=re.IGNORECASE if kind in ("dates", "urls", "times") else 0):
                s, e = m.span()
                if any(s < te and e > ts for ts, te in taken):
                    continue                        # already part of another element
                vals.append(m.group(0))
                taken.append((s, e))
        found[kind] = _uniq(vals)
    # bare integers are noisy: keep those with >= 2 digits or units
    found["numbers"] = [n for n in found["numbers"] if len(re.sub(r"\D", "", n)) >= 2 or not n.isdigit()]
    found["symbols"] = _uniq(c for c in text if c in SYMBOLS)
    found["acronyms"] = _uniq(re.findall(r"\b[A-Z][A-Z0-9]{1,}(?:-[A-Z0-9]+)?\b", text))[:40]
    found["accented_words"] = _uniq(w for w in re.findall(r"\w+", text)
                                    if any(unicodedata.category(c) == "Ll" and ord(c) > 127 for c in w)
                                    or any(ord(c) > 127 and c.isalpha() for c in w))
    found["code_like"] = _uniq(re.findall(r"\b\w+(?:_\w+)+\b", text))
    return found


def keywords(text: str, n: int = 20) -> list[str]:
    """Distinctive words: long, not stopwords, preferring capitalised / rare-looking ones."""
    stop = set("""a an the and or of to in on for with at by from is are was were be been being this that these those it
    its as not no but if so than then there their they them you your we our he she his her which who whom what when where
    how all any each every some such only own same very can will just also into over under about more most other""".split())
    words = re.findall(r"[A-Za-z][A-Za-z0-9-]{3,}", text)
    freq: dict[str, int] = {}
    for w in words:
        if w.lower() in stop:
            continue
        freq[w] = freq.get(w, 0) + 1
    ranked = sorted(freq, key=lambda w: (-(len(w) + 3 * (w[0].isupper()) + 2 * freq[w]), w))
    return ranked[:n]


ENGLISH_STOP = set("the and of to a in is that it for on with as are this be by or not from at an which you your".split())


def detect_language(text: str) -> dict:
    """Tiny heuristic: script from Unicode ranges, English from stop-word share."""
    letters = [c for c in text if c.isalpha()]
    if not letters:
        return {"language": "unknown", "script": "unknown", "english_stopword_share": 0.0}
    dev = sum(1 for c in letters if "ऀ" <= c <= "ॿ")
    beng = sum(1 for c in letters if "ঀ" <= c <= "৿")
    latin = sum(1 for c in letters if c.isascii() or "À" <= c <= "ɏ")
    script = max((("Latin", latin), ("Devanagari", dev), ("Bengali", beng)), key=lambda x: x[1])[0]
    toks = re.findall(r"[a-z]+", text.lower())
    share = sum(t in ENGLISH_STOP for t in toks) / max(1, len(toks))
    lang = "english" if script == "Latin" and share >= 0.12 else ("hindi" if script == "Devanagari" else
                                                                   "unknown" if script == "Latin" else script.lower())
    return {"language": lang, "script": script, "english_stopword_share": round(share, 3)}
