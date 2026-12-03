"""OCR accuracy metrics against master ground truth.

Two ground-truth modes:

* ``full_page`` (synthetic masters): every word on the page is known. CER/WER are
  computed over the whole normalised page.
* ``fields_only`` (dataset masters): only annotated field values are known; labels
  and boilerplate are not. Each field is located in the OCR text by approximate
  substring search and CER/WER are computed over the field values only
  ("field-projected" CER/WER). Extra OCR text outside fields is not an error here.

Field accuracy, important-field failures, reading order and table accuracy are
computed in both modes.
"""
from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field

from .edit_distance import align, find_best_window, levenshtein
from .normalize import compact, normalize_text


@dataclass
class FieldResult:
    key: str
    expected: str
    found: str
    cer: float
    exact_match: bool
    important: bool
    located: bool
    distance: int = 0
    ref_len: int = 0
    match_rule: str = "exact"          # exact | value_equivalent | mismatch


@dataclass
class OCRMetrics:
    gt_coverage: str
    character_error_rate: float
    word_error_rate: float
    character_accuracy: float
    word_accuracy: float
    missing_words: int
    incorrect_words: int
    extra_words: int
    reference_words: int
    reference_chars: int
    field_accuracy: float | None
    field_cer: float | None
    fields_total: int
    fields_correct: int
    important_fields_failed: list[str]
    reading_order_accuracy: float | None
    table_accuracy: float | None
    table_method: str | None
    ocr_empty: bool
    fields: list[FieldResult] = field(default_factory=list)
    word_ops: list = field(default_factory=list)

    def to_dict(self) -> dict:
        d = asdict(self)
        return d


def is_important(key: str, patterns: list[str]) -> bool:
    k = (key or "").lower()
    return any(p in k for p in patterns)


def _snap_tokens(text: str, start: int, end: int) -> str:
    """Expand a character window to whole tokens."""
    while start > 0 and text[start - 1] != " ":
        start -= 1
    while end < len(text) and text[end] != " ":
        end += 1
    return text[start:end].strip()


_VALUE_NOISE = re.compile(r"[\s,$₹€£¥]")


def canonical_value(text: str) -> str:
    """Value-level canonical form: drop currency symbols, thousands separators and spaces only.
    '$4,800.95' == '4800.95', but '$l61.21' != '$161.21' and '08/14/l2032' != '08/14/2032'."""
    return _VALUE_NOISE.sub("", normalize_text(text))


def field_context(expected: str, gt_norm: str, n_tokens: int = 3) -> list[str]:
    """Up to ``n_tokens`` ground-truth words printed right before the field value (its label).
    Empty when the value is not found once in the ground truth."""
    exp = normalize_text(expected)
    if not exp or not gt_norm or gt_norm.count(exp) != 1:
        return []
    return gt_norm[: gt_norm.index(exp)].split()[-n_tokens:]


def _locate_with_context(exp: str, context: list[str], ocr_norm: str) -> str | None:
    """Find ``context + value`` in the OCR text and return the OCR words aligned to the value.
    This stops a value from being 'found' elsewhere on the page (e.g. the same amount in a table)."""
    if not context:
        return None
    probe = " ".join(context + [exp])
    dist, s, e = find_best_window(probe, ocr_norm)
    if dist / max(1, len(probe)) > 0.5:
        return None
    window = _snap_tokens(ocr_norm, s, e).split()
    a = align(context + exp.split(), window)
    ref_i, hyp = 0, []
    for op, _r, h in a.ops:
        if op == "insert":
            if ref_i > len(context):        # extra words inside the value
                hyp.append(h)
            continue
        if ref_i >= len(context) and h is not None:
            hyp.append(h)
        ref_i += 1
    found = " ".join(hyp)
    # OCR sometimes glues the label onto the value ("date:06/02/2026"); drop the glued label
    label = context[-1]
    if found.startswith(label) and len(found) > len(label) and not found[len(label)].isalnum():
        found = found[len(label):].lstrip(":-.;/ ")
    return found


def compare_field(key: str, expected: str, ocr_norm: str, ocr_compact: str, comb: bool,
                  patterns: list[str], max_cer: float = 0.0, context: list[str] | None = None) -> FieldResult:
    located_text = None if comb else _locate_with_context(normalize_text(expected), context or [], ocr_norm)
    if located_text is not None:
        exp = normalize_text(expected)
        found = located_text
        dist = levenshtein(exp, found)
    elif comb:
        exp = compact(expected)
        dist, s, e = find_best_window(exp, ocr_compact)
        found = ocr_compact[s:e]
    else:
        exp = normalize_text(expected)
        dist, s, e = find_best_window(exp, ocr_norm)
        found = ocr_norm[s:e]
        # prefer whole-token window when it is at least as good
        snapped = _snap_tokens(ocr_norm, s, e) if found else ""
        if snapped and levenshtein(exp, snapped) <= dist:
            dist, found = levenshtein(exp, snapped), snapped
    cer = dist / max(1, len(exp))
    exact = cer <= max_cer
    rule = "exact" if exact else "mismatch"
    if not exact and found and canonical_value(expected) and canonical_value(expected) == canonical_value(found):
        exact, rule = True, "value_equivalent"
    return FieldResult(key=key, expected=expected, found=found, cer=round(min(cer, 1.0), 4),
                       exact_match=exact, important=is_important(key, patterns),
                       located=cer < 0.5, distance=int(min(dist, len(exp))), ref_len=len(exp), match_rule=rule)


def _concordance(positions: list[int]) -> float | None:
    if len(positions) < 2:
        return None
    good = total = 0
    for i in range(len(positions)):
        for j in range(i + 1, len(positions)):
            total += 1
            good += positions[i] < positions[j]
    return good / total


def reading_order_accuracy(units: list[str], ocr_norm: str) -> float | None:
    """Fraction of ground-truth unit pairs that appear in the same order in the OCR text.
    ``units`` are in ground-truth reading order (blocks or fields)."""
    positions = []
    for u in units:
        probe = normalize_text(u)[:60]
        if len(probe) < 4:
            continue
        dist, s, _e = find_best_window(probe, ocr_norm)
        if dist / len(probe) < 0.4:
            positions.append(s)
    return _concordance(positions)


def table_accuracy(gt_tables: list[dict], extracted_tables: list[list[list[str]]] | None,
                   ocr_norm: str) -> tuple[float | None, str | None]:
    """Share of ground-truth table cells recovered exactly (normalised).
    Uses extracted table cells when the provider returns tables, otherwise falls back
    to searching the OCR text."""
    cells = [normalize_text(c) for t in gt_tables for row in t.get("rows", []) for c in row]
    cells = [c for c in cells if c]
    if not cells:
        return None, None
    if extracted_tables:
        pool: dict[str, int] = {}
        for t in extracted_tables:
            for row in t:
                for c in row:
                    n = normalize_text(c)
                    pool[n] = pool.get(n, 0) + 1
        hit = 0
        for c in cells:
            if pool.get(c, 0) > 0:
                pool[c] -= 1
                hit += 1
        return hit / len(cells), "extracted_table_cells"
    hit = sum(1 for c in cells if find_best_window(c, ocr_norm)[0] == 0)
    return hit / len(cells), "ocr_text_search"


def compute_metrics(ocr_text: str, master: dict, patterns: list[str], important_max_cer: float = 0.0,
                    extracted_tables: list | None = None) -> OCRMetrics:
    gt_text = master.get("ground_truth_text") or ""
    coverage = master.get("gt_coverage") or "full_page"
    fields = [f for f in (master.get("expected_fields") or master.get("fields") or [])
              if f.get("scored", True) and str(f.get("value") or "").strip()]
    layout = master.get("layout_metadata") or {}
    ocr_norm = normalize_text(ocr_text)
    ocr_comp = ocr_norm.replace(" ", "")
    empty = len(ocr_norm) == 0

    gt_norm_full = normalize_text(gt_text) if coverage == "full_page" else ""
    field_results = [compare_field(f["key"], str(f["value"]), ocr_norm, ocr_comp, bool(f.get("comb")),
                                   patterns, important_max_cer,
                                   context=field_context(str(f["value"]), gt_norm_full)) for f in fields]

    if coverage == "fields_only":
        ref_chars = sum(fr.ref_len for fr in field_results)
        char_dist = sum(fr.distance for fr in field_results)
        s = d = i = n_ref = 0
        ops: list = []
        for fr in field_results:
            ref_toks = normalize_text(fr.expected).split()
            hyp_toks = fr.found.split() if fr.located else []
            a = align(ref_toks, hyp_toks)
            s, d, i, n_ref = s + a.substitutions, d + a.deletions, i + a.insertions, n_ref + len(ref_toks)
            ops.extend(a.ops)
        units = [b.get("text", "") for b in layout.get("blocks", [])] or [f.expected for f in field_results]
    else:
        gt_norm = normalize_text(gt_text)
        ref_chars = len(gt_norm)
        char_dist = levenshtein(gt_norm, ocr_norm)
        ref_toks = gt_norm.split()
        a = align(ref_toks, ocr_norm.split())
        s, d, i, n_ref, ops = a.substitutions, a.deletions, a.insertions, len(ref_toks), a.ops
        blocks = sorted(layout.get("blocks", []), key=lambda b: b.get("reading_order", b.get("order", 0)))
        units = [b.get("text", "") for b in blocks if b.get("kind") != "table"]
        if not units:
            units = [p for p in re.split(r"\n\s*\n", gt_text) if p.strip()]

    cer = char_dist / max(1, ref_chars)
    wer = (s + d + i) / max(1, n_ref)
    n_fields = len(field_results)
    n_correct = sum(fr.exact_match for fr in field_results)
    tab_acc, tab_method = table_accuracy(layout.get("tables", []), extracted_tables, ocr_norm)
    return OCRMetrics(
        gt_coverage=coverage,
        character_error_rate=round(cer, 4), word_error_rate=round(wer, 4),
        character_accuracy=round(max(0.0, 1.0 - cer), 4), word_accuracy=round(max(0.0, 1.0 - wer), 4),
        missing_words=d, incorrect_words=s, extra_words=i, reference_words=n_ref, reference_chars=ref_chars,
        field_accuracy=round(n_correct / n_fields, 4) if n_fields else None,
        field_cer=round(sum(fr.cer for fr in field_results) / n_fields, 4) if n_fields else None,
        fields_total=n_fields, fields_correct=n_correct,
        important_fields_failed=[fr.key for fr in field_results if fr.important and not fr.exact_match],
        reading_order_accuracy=None if empty else _round(reading_order_accuracy(units, ocr_norm)),
        table_accuracy=_round(tab_acc), table_method=tab_method,
        ocr_empty=empty, fields=field_results, word_ops=ops,
    )


def _round(x):
    return None if x is None else round(x, 4)
