"""Per-page OCR test cases.

``build_profile`` turns the master page (ground truth + its own analysis) into the
*inputs* for testing; ``test_plan`` lists every test case with its expected value;
``evaluate_page`` runs all cases on one page and returns the results.

Status values: PASS, WARNING, FAIL, N/A (element not present on the master page).
"""
from __future__ import annotations

import re
import statistics as st
from dataclasses import asdict, dataclass

from ..evaluation.paper_metrics import paper_metrics
from ..evaluation.edit_distance import find_best_window, levenshtein
from ..evaluation.metrics import compute_metrics
from ..evaluation.normalize import normalize_text
from .analysis import dehyphenate, line_groups, nfkc, vocab_of
from .entities import detect_language, extract, keywords

# Thresholds (pass, warning) used by the checks below.
T = {
    "char_acc": (0.95, 0.85), "word_acc": (0.90, 0.75), "conf": (85, 70), "keywords": (0.95, 0.8),
    "case": (0.95, 0.8), "punct": (0.85, 0.65), "junk": (0.05, 0.15), "reading_order": (0.95, 0.8),
    "ratio_lo": (0.8, 0.6), "found": (1.0, 0.5), "sharp": (0.7, 0.5), "bright": (0.85, 0.65),
    "contrast": (0.8, 0.6), "noise": (2.0, 3.5), "deform": (2.0, 4.0), "skew": (1.0, 2.5),
    "time_ms": (15000, 30000), "hierarchy": (0.25, 0.4), "match": (0.90, 0.80),
}


@dataclass
class CaseResult:
    id: str
    category: str
    name: str
    expected: str
    actual: str
    metric: float | None
    status: str
    detail: str = ""

    def to_dict(self) -> dict:
        return asdict(self)


def grade(v: float | None, pass_th: float, warn_th: float, higher_is_better: bool = True) -> str:
    if v is None:
        return "N/A"
    if higher_is_better:
        return "PASS" if v >= pass_th else "WARNING" if v >= warn_th else "FAIL"
    return "PASS" if v <= pass_th else "WARNING" if v <= warn_th else "FAIL"


def pct(v) -> str:
    return "–" if v is None else f"{v:.1%}"


# --------------------------------------------------------------------------- phrase helpers

def found(phrase: str, norm_text: str, max_cer: float = 0.0) -> bool:
    p = normalize_text(phrase)
    if not p:
        return False
    if max_cer == 0.0:
        return f" {p} " in f" {norm_text} " or p in norm_text
    d, _s, _e = find_best_window(p, norm_text)
    return d / len(p) <= max_cer


def found_case_sensitive(token: str, raw_text: str) -> bool:
    toks = {t.strip(".,;:()[]\"'“”‘’!?") for t in nfkc(raw_text).split()}
    if " " in token:
        return re.sub(r"\s+", " ", token) in re.sub(r"\s+", " ", nfkc(raw_text))
    return token in toks


def phrase_heights(phrase: str, words) -> float | None:
    """Median OCR box height of the words that best match ``phrase``."""
    target = normalize_text(phrase).split()
    if not target or not words:
        return None
    toks = [normalize_text(w.text) for w in words]
    n = len(target)
    best, best_i = 0.0, -1
    for i in range(0, max(1, len(toks) - n + 1)):
        window = toks[i:i + n]
        score = sum(1 for a, b in zip(window, target) if a == b or (len(b) > 3 and levenshtein(a, b) <= 1)) / n
        if score > best:
            best, best_i = score, i
    if best < 0.6:
        return None
    return float(st.median(w.height for w in words[best_i:best_i + n]))


def ratio(found_n: int, total: int) -> float | None:
    return None if total == 0 else found_n / total


# --------------------------------------------------------------------------- master profile

def build_profile(gt: dict, master: dict, master_metrics_ref: dict | None = None) -> dict:
    """Inputs for every test case, derived from the master page and its ground truth."""
    text = nfkc(gt["ground_truth_text"])
    blocks = gt.get("blocks") or [{"kind": "paragraph", "text": b} for b in re.split(r"\n\s*\n", text) if b.strip()]
    ann = gt.get("annotations") or {}
    ent = extract(text)
    words = master["words"]
    body_h = master["layout"]["body_text_height_px"] or 1
    title = next((b["text"] for b in blocks if b["kind"] == "title"), blocks[0]["text"] if blocks else "")
    headings = [b["text"] for b in blocks if b["kind"] in ("heading", "subtitle")]
    title_h = phrase_heights(title, words)
    heading_h = [h for h in (phrase_heights(x, words) for x in headings) if h]
    # small text: master OCR lines clearly smaller than body text
    small = []
    for ln in line_groups(words):
        hs = [w.height for w in ln if w.text.isalpha() and len(w.text) >= 3]
        if len(ln) >= 3 and hs and st.median(hs) < 0.72 * body_h:
            line = " ".join(w.text for w in ln)
            d, s, e = find_best_window(normalize_text(line)[:50], normalize_text(text))
            if d / max(1, len(normalize_text(line)[:50])) < 0.35:
                small.append(normalize_text(text)[s:e])
    vocab = vocab_of(text)
    _dh, joined = dehyphenate(master["text"], vocab)
    hyphen_words = sorted({j for j in joined if j.lower() in vocab})
    return {
        "document_name": gt.get("document_name"), "language": gt.get("language", "english"),
        "script": gt.get("script", "Latin"), "ground_truth_source": gt.get("ground_truth_source", "provided"),
        "ground_truth_text": text, "blocks": blocks, "word_count": len(text.split()),
        "title": title, "headings": headings,
        "list_items": [b["text"] for b in blocks if b["kind"] == "list_item"],
        "bold": ann.get("bold_phrases", []), "italic": ann.get("italic_phrases", []),
        "code": ann.get("code_tokens", []) + [c for c in ent["code_like"] if c not in ann.get("code_tokens", [])],
        "logo_text": ann.get("logo_text", []), "confusables": ann.get("confusable_tokens", []),
        "notes": ann.get("notes", []),
        "entities": ent, "keywords": keywords(text, 20), "language_detected": detect_language(text),
        "columns": gt.get("columns") or master["layout"]["columns"],
        "master_layout": master["layout"], "small_text": small[:12], "hyphenated_words": hyphen_words,
        "typography": {"title_height_px": title_h, "heading_height_px": round(st.median(heading_h), 1) if heading_h else None,
                       "body_height_px": body_h,
                       "title_to_body": round(title_h / body_h, 3) if title_h else None,
                       "heading_to_body": round(st.median(heading_h) / body_h, 3) if heading_h else None},
        "qr": master["qr"], "quality": master["quality"], "deformation": master["deformation"],
        "punctuation": [c for c in text if unicodedata_is_punct(c)],
    }


def unicodedata_is_punct(c: str) -> bool:
    import unicodedata

    return unicodedata.category(c).startswith("P")


# --------------------------------------------------------------------------- catalog

CATALOG = [
    # id, category, name, how the expected value is described
    ("IMG-01", "Image & capture", "Page is readable (not blank)", "ink present on the page"),
    ("IMG-02", "Image & capture", "Orientation detected and corrected", "page read upright after auto-rotation"),
    ("IMG-03", "Image & capture", "Skew within tolerance", "residual skew ≤ 1° (warn ≤ 2.5°)"),
    ("IMG-04", "Image & capture", "Clarity / sharpness", "≥ 70% of master sharpness"),
    ("IMG-05", "Image & capture", "Lighting / brightness", "≥ 85% of master paper brightness"),
    ("IMG-06", "Image & capture", "Contrast", "≥ 80% of master contrast"),
    ("IMG-07", "Image & capture", "Noise", "≤ 2× master noise"),
    ("IMG-08", "Image & capture", "Completeness (nothing cropped)", "first and last text blocks present; ≥ 90% of blocks"),
    ("IMG-09", "Image & capture", "Paper deformation (crumples, folds)", "≤ 2× master deformation index"),
    ("MAT-01", "Document matching", "Matched to the correct master", "this document's master ranked first"),
    ("MAT-02", "Document matching", "Match confidence", "score ≥ 90% (warn ≥ 80%)"),
    ("OCR-01", "Text recognition", "Text returned", "≥ 50% of master word count"),
    ("OCR-02", "Text recognition", "Character accuracy", "≥ 95% (warn ≥ 85%)"),
    ("OCR-03", "Text recognition", "Word accuracy", "≥ 90% (warn ≥ 75%)"),
    ("OCR-04", "Text recognition", "OCR confidence", "mean word confidence ≥ 85"),
    ("OCR-05", "Text recognition", "Keyword recall", "top-20 distinctive keywords found"),
    ("OCR-06", "Text recognition", "Letter case preserved", "acronyms / UPPERCASE words exact"),
    ("OCR-07", "Text recognition", "Punctuation", "punctuation marks reproduced"),
    ("OCR-08", "Text recognition", "Look-alike characters", "tokens with confusable glyphs (AI/Al, 0/O, 1/l) exact"),
    ("OCR-09", "Text recognition", "No junk / hallucinated text", "≤ 5% of OCR words not in the master"),
    ("LAY-01", "Layout & structure", "Reading order", "blocks in master order"),
    ("LAY-02", "Layout & structure", "Column detection", "same number of text columns"),
    ("LAY-03", "Layout & structure", "Paragraph count", "within ±20% of master"),
    ("LAY-04", "Layout & structure", "Line count", "within ±20% of master"),
    ("LAY-05", "Layout & structure", "Headings recognised", "every heading exact"),
    ("LAY-06", "Layout & structure", "List / bullet items", "every list item found"),
    ("LAY-07", "Layout & structure", "Line-end hyphenation", "hyphen-split words rejoined"),
    ("TYP-01", "Typography (font & size)", "Title (largest font) exact", "title text exact"),
    ("TYP-02", "Typography (font & size)", "Font-size hierarchy", "title/heading-to-body size ratios within 25%"),
    ("TYP-03", "Typography (font & size)", "Small-font text", "small lines found (CER ≤ 10%)"),
    ("TYP-04", "Typography (font & size)", "Bold text", "bold phrases exact"),
    ("TYP-05", "Typography (font & size)", "Italic text", "italic phrases exact"),
    ("TYP-06", "Typography (font & size)", "Monospace / code tokens", "code tokens exact (case-sensitive)"),
    ("TYP-07", "Typography (font & size)", "Logo / wordmark text", "logo text recognised (informational)"),
    ("ENT-01", "Content elements", "Dates", "all dates exact"),
    ("ENT-02", "Content elements", "Times & durations", "all time values exact"),
    ("ENT-03", "Content elements", "URLs / web addresses", "all URLs exact"),
    ("ENT-04", "Content elements", "Email addresses", "all emails exact"),
    ("ENT-05", "Content elements", "Numbers & units", "all numbers exact"),
    ("ENT-06", "Content elements", "Identifiers & versions", "IDs / versions exact"),
    ("ENT-07", "Content elements", "Special symbols", "symbols reproduced (| & → ≤ × “ ” ...)"),
    ("ENT-08", "Content elements", "Citations / brackets", "citations like [1] exact"),
    ("ENT-09", "Content elements", "QR code", "QR decodes to the master's payload"),
    ("LNG-01", "Language", "Language & script", "same language and script as master"),
    ("LNG-02", "Language", "Accented / non-ASCII characters", "accented words exact"),
    ("PRF-01", "Performance", "Processing time", "≤ 15 s per page (warn ≤ 30 s)"),
]
CATEGORIES = list(dict.fromkeys(c[1] for c in CATALOG))


def _list(v, n=6) -> str:
    v = list(v)
    return (", ".join(map(str, v[:n])) + (f" … (+{len(v) - n})" if len(v) > n else "")) if v else "none on master"


def expected_value(cid: str, P: dict) -> tuple[str, bool]:
    """Human-readable expected value and whether the case applies to this document."""
    e = P["entities"]
    t = P["typography"]
    m = {
        "IMG-01": (f"{P['word_count']} words of text", True),
        "IMG-02": ("upright text", True),
        "IMG-03": ("≤ 1.0°", True),
        "IMG-04": (f"sharpness ≥ {0.7 * P['quality']['sharpness']:.2f}", True),
        "IMG-05": (f"brightness ≥ {0.85 * P['quality']['brightness']:.2f}", True),
        "IMG-06": (f"contrast ≥ {0.8 * P['quality']['contrast']:.2f}", True),
        "IMG-07": (f"noise ≤ {2 * max(P['quality']['noise'], 0.002):.4f}", True),
        "IMG-08": (f"{len(P['blocks'])} blocks, first “{P['blocks'][0]['text'][:30]}”", True),
        "IMG-09": (f"index ≤ {2 * max(P['deformation'], 0.5):.2f}", True),
        "MAT-01": ("this document's master", True),
        "MAT-02": ("≥ 90%", True),
        "OCR-01": (f"≥ {P['word_count'] // 2} words", True),
        "OCR-02": ("≥ 95%", True), "OCR-03": ("≥ 90%", True), "OCR-04": ("≥ 85", True),
        "OCR-05": (_list(P["keywords"]), bool(P["keywords"])),
        "OCR-06": (_list(e["acronyms"]), bool(e["acronyms"])),
        "OCR-07": (f"{len(P['punctuation'])} punctuation marks", bool(P["punctuation"])),
        "OCR-08": (_list(P["confusables"]), bool(P["confusables"])),
        "OCR-09": ("≤ 5% junk words", True),
        "LAY-01": (f"{len(P['blocks'])} blocks in order", len(P["blocks"]) >= 2),
        "LAY-02": (f"{P['columns']} column(s)", True),
        "LAY-03": (f"≈ {P['master_layout']['paragraphs']} paragraphs", True),
        "LAY-04": (f"≈ {P['master_layout']['lines']} lines", True),
        "LAY-05": (_list(P["headings"]), bool(P["headings"])),
        "LAY-06": (f"{len(P['list_items'])} items", bool(P["list_items"])),
        "LAY-07": (_list(P["hyphenated_words"]), bool(P["hyphenated_words"])),
        "TYP-01": (P["title"], bool(P["title"])),
        "TYP-02": (f"title {t['title_to_body'] or '–'}× body, heading {t['heading_to_body'] or '–'}× body",
                   bool(t["title_to_body"] or t["heading_to_body"])),
        "TYP-03": (f"{len(P['small_text'])} small line(s)", bool(P["small_text"])),
        "TYP-04": (_list(P["bold"]), bool(P["bold"])),
        "TYP-05": (_list(P["italic"]), bool(P["italic"])),
        "TYP-06": (_list(P["code"]), bool(P["code"])),
        "TYP-07": (_list(P["logo_text"]), bool(P["logo_text"])),
        "ENT-01": (_list(e["dates"]), bool(e["dates"])),
        "ENT-02": (_list(e["times"]), bool(e["times"])),
        "ENT-03": (_list(e["urls"]), bool(e["urls"])),
        "ENT-04": (_list(e["emails"]), bool(e["emails"])),
        "ENT-05": (_list(e["numbers"]), bool(e["numbers"])),
        "ENT-06": (_list(e["identifiers"]), bool(e["identifiers"])),
        "ENT-07": (" ".join(e["symbols"]), bool(e["symbols"])),
        "ENT-08": (_list(e["citations"]), bool(e["citations"])),
        "ENT-09": (_list(P["qr"]), bool(P["qr"])),
        "LNG-01": (f"{P['language_detected']['language']} / {P['language_detected']['script']}", True),
        "LNG-02": (_list(e["accented_words"]), bool(e["accented_words"])),
        "PRF-01": ("≤ 15 s", True),
    }
    return m[cid]


def test_plan(P: dict) -> list[dict]:
    plan = []
    for cid, cat, name, rule in CATALOG:
        exp, applies = expected_value(cid, P)
        plan.append({"id": cid, "category": cat, "name": name, "rule": rule, "expected": exp,
                     "applicable": applies})
    return plan


# --------------------------------------------------------------------------- evaluation

def prepare_text(ocr_text: str, P: dict) -> str:
    text, _ = dehyphenate(nfkc(ocr_text), vocab_of(P["ground_truth_text"]))
    return text


def master_as_reference(P: dict) -> dict:
    e = P["entities"]
    fields = []
    for kind, key in (("dates", "date"), ("urls", "url"), ("identifiers", "identifier")):
        fields += [{"key": f"{key}_{i + 1}", "value": v, "scored": True} for i, v in enumerate(e[kind])]
    blocks = [{"text": b["text"], "reading_order": i, "kind": b["kind"]} for i, b in enumerate(P["blocks"])]
    return {"ground_truth_text": P["ground_truth_text"], "gt_coverage": "full_page", "expected_fields": fields,
            "layout_metadata": {"blocks": blocks}}


def evaluate_page(P: dict, A: dict, match: dict, master_id: str, processing_ms: float,
                  important_patterns: list[str]) -> dict:
    raw = A["text"]
    text = prepare_text(raw, P)
    norm = normalize_text(text)
    ref = master_as_reference(P)
    # full page (order-sensitive): reading order, important fields, full-page CER
    M_full = compute_metrics(text, ref, list(important_patterns) + ["url", "identifier"])
    # recognition accuracy (order-independent): every ground-truth block is located in the OCR text
    # and scored on its own, so a different reading order does not count as misrecognised characters
    block_ref = {"ground_truth_text": P["ground_truth_text"], "gt_coverage": "fields_only", "layout_metadata": {},
                 "expected_fields": [{"key": f"block_{i + 1}", "value": b["text"], "scored": True}
                                     for i, b in enumerate(P["blocks"])]}
    M = compute_metrics(text, block_ref, [])
    e = P["entities"]
    q, mq = A["quality"], P["quality"]
    out: list[CaseResult] = []
    plan = {p["id"]: p for p in test_plan(P)}

    def add(cid, status, actual, metric=None, detail=""):
        _c, cat, name, _r = next(c for c in CATALOG if c[0] == cid)
        if not plan[cid]["applicable"]:
            status, actual, metric = "N/A", "element not on master page", None
        out.append(CaseResult(cid, cat, name, plan[cid]["expected"], actual, metric, status, detail))

    def presence(cid, items, finder):
        items = list(items)
        hits = [x for x in items if finder(x)]
        miss = [x for x in items if x not in hits]
        r = ratio(len(hits), len(items))
        add(cid, grade(r, *T["found"]), f"{len(hits)}/{len(items)} found" + (f"; missing: {_list(miss, 4)}" if miss else ""), r)

    # Image & capture
    ink = q["ink_ratio"]
    add("IMG-01", "PASS" if ink >= 0.002 and len(A["words"]) > 0 else "FAIL", f"ink ratio {ink:.4f}, {len(A['words'])} words", ink)
    rot = A["rotation_applied"]
    upright_ok = M.character_accuracy >= 0.5 or (A["mean_confidence"] or 0) >= 60
    add("IMG-02", "PASS" if upright_ok else "FAIL",
        f"rotated {rot}° (OSD {A['osd'].get('rotate')}°, conf {A['osd'].get('confidence', 0):.1f})", float(rot),
        "orientation candidates tried: " + ", ".join(f"{c}°" for c in A["orientation_candidates"]))
    sk = abs(q["skew_deg"])
    add("IMG-03", grade(sk, *T["skew"], higher_is_better=False), f"{q['skew_deg']:+.1f}° after rotation", sk)
    r = q["sharpness"] / max(mq["sharpness"], 1e-6)
    add("IMG-04", grade(r, *T["sharp"]), f"sharpness {q['sharpness']:.2f} ({r:.0%} of master)", round(r, 3))
    r = q["brightness"] / max(mq["brightness"], 1e-6)
    add("IMG-05", grade(r, *T["bright"]), f"brightness {q['brightness']:.2f} ({r:.0%} of master)", round(r, 3))
    r = q["contrast"] / max(mq["contrast"], 1e-6)
    add("IMG-06", grade(r, *T["contrast"]), f"contrast {q['contrast']:.2f} ({r:.0%} of master)", round(r, 3))
    r = q["noise"] / max(mq["noise"], 0.002)
    add("IMG-07", grade(r, *T["noise"], higher_is_better=False), f"noise {q['noise']:.4f} ({r:.1f}× master)", round(r, 3))
    blocks = [b["text"] for b in P["blocks"]]
    present = [found(b[:60], norm, 0.3) for b in blocks]
    first_last = present[0] and present[-1]
    cov = sum(present) / len(present)
    add("IMG-08", "PASS" if first_last and cov >= 0.9 else "WARNING" if cov >= 0.7 else "FAIL",
        f"{sum(present)}/{len(present)} blocks found; first {'✓' if present[0] else '✗'} last {'✓' if present[-1] else '✗'}", round(cov, 3))
    r = A["deformation"] / max(P["deformation"], 0.5)
    add("IMG-09", grade(r, *T["deform"], higher_is_better=False), f"index {A['deformation']:.2f} ({r:.1f}× master)", round(r, 3))

    # Matching
    top = match.get("best_candidate_id")
    add("MAT-01", "PASS" if top == master_id else "FAIL", f"best match: {top} ({match.get('match_score', 0):.1%})",
        1.0 if top == master_id else 0.0)
    add("MAT-02", grade(match.get("match_score"), *T["match"]), f"{match.get('match_score', 0):.1%} – {match.get('status')}",
        match.get("match_score"))

    # Text recognition
    n_words = len(norm.split())
    r = n_words / max(1, P["word_count"])
    add("OCR-01", "PASS" if r >= 0.5 else "FAIL", f"{n_words} words ({r:.0%} of master)", round(r, 3))
    add("OCR-02", grade(M.character_accuracy, *T["char_acc"]), f"{pct(M.character_accuracy)} (CER {pct(M.character_error_rate)})", M.character_accuracy)
    add("OCR-03", grade(M.word_accuracy, *T["word_acc"]),
        f"{pct(M.word_accuracy)} (WER {pct(M.word_error_rate)}; missing {M.missing_words}, wrong {M.incorrect_words}, extra {M.extra_words})",
        M.word_accuracy)
    if A["mean_confidence"] is None:
        add("OCR-04", "N/A", "engine reports no per-word confidence", None)
    else:
        add("OCR-04", grade(A["mean_confidence"], *T["conf"]), f"mean {A['mean_confidence']:.1f}", A["mean_confidence"])
    hits = [k for k in P["keywords"] if found(k, norm)]
    r = ratio(len(hits), len(P["keywords"]))
    add("OCR-05", grade(r, *T["keywords"]), f"{len(hits)}/{len(P['keywords'])} keywords", r)
    hits = [a for a in e["acronyms"] if found_case_sensitive(a, text)]
    r = ratio(len(hits), len(e["acronyms"]))
    add("OCR-06", grade(r, *T["case"]), f"{len(hits)}/{len(e['acronyms'])} exact; missing: {_list([a for a in e['acronyms'] if a not in hits], 5)}", r)
    from collections import Counter

    gp, op = Counter(P["punctuation"]), Counter(c for c in text if unicodedata_is_punct(c))
    r = ratio(sum(min(v, op[k]) for k, v in gp.items()), sum(gp.values()))
    add("OCR-07", grade(r, *T["punct"]), f"{pct(r)} of punctuation marks reproduced", r)
    presence("OCR-08", P["confusables"], lambda t: found_case_sensitive(t, text))
    gt_vocab = {w for w in normalize_text(P["ground_truth_text"]).split()}
    toks = norm.split()
    junk = [t for t in toks if t not in gt_vocab and not (len(t) > 3 and any(abs(len(t) - len(g)) <= 1 and levenshtein(t, g) <= 1 for g in gt_vocab))]
    r = ratio(len(junk), len(toks))
    add("OCR-09", grade(r, *T["junk"], higher_is_better=False) if r is not None else "FAIL",
        f"{len(junk)} junk words ({pct(r)})" + (f": {_list(junk, 6)}" if junk else ""), r)

    # Layout
    add("LAY-01", grade(M_full.reading_order_accuracy, *T["reading_order"]),
        f"{pct(M_full.reading_order_accuracy)} of block pairs in order (full-page CER incl. order effects: "
        f"{pct(M_full.character_error_rate)})", M_full.reading_order_accuracy)
    cols = A["layout"]["columns"]
    add("LAY-02", "PASS" if cols == P["columns"] else "WARNING", f"{cols} column(s) detected", float(cols))
    r = A["layout"]["paragraphs"] / max(1, P["master_layout"]["paragraphs"])
    add("LAY-03", "PASS" if 0.8 <= r <= 1.25 else "WARNING" if 0.6 <= r <= 1.6 else "FAIL", f"{A['layout']['paragraphs']} paragraphs ({r:.2f}× master)", round(r, 3))
    r = A["layout"]["lines"] / max(1, P["master_layout"]["lines"])
    add("LAY-04", "PASS" if 0.8 <= r <= 1.25 else "WARNING" if 0.6 <= r <= 1.6 else "FAIL", f"{A['layout']['lines']} lines ({r:.2f}× master)", round(r, 3))
    presence("LAY-05", P["headings"], lambda h: found(h, norm))
    presence("LAY-06", P["list_items"], lambda li: found(" ".join(normalize_text(li).split()[:8]), norm, 0.1))
    presence("LAY-07", P["hyphenated_words"], lambda w: found(w, norm))

    # Typography
    add("TYP-01", "PASS" if found(P["title"], norm) else ("WARNING" if found(P["title"], norm, 0.15) else "FAIL"),
        "exact" if found(P["title"], norm) else "not exact", None)
    t = P["typography"]
    body = A["layout"]["body_text_height_px"] or 1
    devs = []
    th = phrase_heights(P["title"], A["words"])
    if th and t["title_to_body"]:
        devs.append(abs(th / body - t["title_to_body"]) / t["title_to_body"])
    hh = [h for h in (phrase_heights(x, A["words"]) for x in P["headings"]) if h]
    if hh and t["heading_to_body"]:
        devs.append(abs(st.median(hh) / body - t["heading_to_body"]) / t["heading_to_body"])
    dev = max(devs) if devs else None
    add("TYP-02", grade(dev, *T["hierarchy"], higher_is_better=False) if dev is not None else "WARNING",
        (f"max ratio deviation {dev:.0%}" if dev is not None else "title/headings not located") +
        (f"; title {th / body:.2f}× body" if th else ""), dev)
    presence("TYP-03", P["small_text"], lambda s: found(s[:50], norm, 0.1))
    spans = A.get("styled_spans")
    if spans is None:                     # Tesseract: no font style output, so check the text of the phrases
        presence("TYP-04", P["bold"], lambda b: found(b, norm))
        presence("TYP-05", P["italic"], lambda b: found(b, norm))
        presence("TYP-06", P["code"], lambda c: found_case_sensitive(c, text))
    else:                                 # Adobe Extract: the phrase must be read AND carry the style
        styled("TYP-04", P["bold"], spans, "bold", lambda b: found(b, norm), add)
        styled("TYP-05", P["italic"], spans, "italic", lambda b: found(b, norm), add)
        styled("TYP-06", P["code"], spans, "monospaced", lambda c: found_case_sensitive(c, text), add)
    lt = [x for x in P["logo_text"] if found(x, norm, 0.2)]
    r = ratio(len(lt), len(P["logo_text"]))
    add("TYP-07", "PASS" if r == 1 else "WARNING", f"{len(lt)}/{len(P['logo_text'])} recognised (informational)", r)

    # Content elements
    presence("ENT-01", e["dates"], lambda d: found(d, norm))
    presence("ENT-02", e["times"], lambda d: found(d, norm))
    presence("ENT-03", e["urls"], lambda u: found(u, norm))
    presence("ENT-04", e["emails"], lambda u: found(u, norm))
    presence("ENT-05", e["numbers"], lambda u: found(u, norm))
    presence("ENT-06", e["identifiers"], lambda u: found(u, norm))
    presence("ENT-07", e["symbols"], lambda c: c in text)
    presence("ENT-08", e["citations"], lambda c: c in text)
    qr_hits = [x for x in P["qr"] if x in A["qr"]]
    add("ENT-09", "PASS" if P["qr"] and len(qr_hits) == len(P["qr"]) else "FAIL",
        f"decoded: {_list(A['qr'], 2)}", ratio(len(qr_hits), len(P["qr"])))

    # Language
    lang = detect_language(text)
    ok = lang["script"] == P["language_detected"]["script"] and lang["language"] == P["language_detected"]["language"]
    add("LNG-01", "PASS" if ok else "FAIL", f"{lang['language']} / {lang['script']}", lang["english_stopword_share"])
    presence("LNG-02", e["accented_words"], lambda w: found(w, norm))

    # Performance
    add("PRF-01", grade(processing_ms, *T["time_ms"], higher_is_better=False), f"{processing_ms / 1000:.1f} s", processing_ms)

    cases = [c.to_dict() for c in out]
    counts = {s: sum(c["status"] == s for c in cases) for s in ("PASS", "WARNING", "FAIL", "N/A")}
    applicable = len(cases) - counts["N/A"]
    return {"cases": cases, "counts": counts, "applicable": applicable,
            "pass_rate": round(counts["PASS"] / applicable, 4) if applicable else None,
            "metrics": {**{k: getattr(M, k) for k in ("character_accuracy", "word_accuracy", "character_error_rate",
                                                      "word_error_rate", "missing_words", "incorrect_words",
                                                      "extra_words")},
                        "reading_order_accuracy": M_full.reading_order_accuracy,
                        # FCA, SSA, OSSA, TLA and accuracy by character class (Shu et al. 2024, Section III)
                        **paper_metrics(P["ground_truth_text"], text),
                        "full_page_character_error_rate": M_full.character_error_rate,
                        "full_page_word_error_rate": M_full.word_error_rate,
                        "field_accuracy": M_full.field_accuracy,
                        "important_fields_failed": M_full.important_fields_failed,
                        "accuracy_method": "block-aligned (order-independent)"},
            "fields": [f.__dict__ for f in M_full.fields], "block_results": [f.__dict__ for f in M.fields],
            "prepared_text": text, "ocr_empty": M_full.ocr_empty}


def styled(cid, items, spans, attr, text_found, add) -> None:
    """Style-aware presence check (engines that report fonts)."""
    items = list(items)
    style_text = normalize_text(" ".join(sp["text"] for sp in spans if sp.get(attr)))
    ok, text_only, missing = [], [], []
    for x in items:
        if not text_found(x):
            missing.append(x)
        elif found(x, style_text, 0.1):
            ok.append(x)
        else:
            text_only.append(x)
    r = ratio(len(ok), len(items))
    actual = f"{len(ok)}/{len(items)} read with {attr} style"
    if text_only:
        actual += f"; read but not {attr}: {_list(text_only, 3)}"
    if missing:
        actual += f"; not read: {_list(missing, 3)}"
    add(cid, grade(r, *T["found"]), actual, r, "font style from Adobe PDF Extract")


test_plan.__test__ = False   # not a pytest test
