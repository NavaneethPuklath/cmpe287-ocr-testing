"""End-to-end test of one scanned document:

    scan -> page features + image quality -> OCR (Adobe or mock) -> match against
    all masters -> OCR metrics vs ground truth -> decision table -> stored result

Matching accuracy, OCR accuracy, layout/reading order, field accuracy and timing
are kept as separate sections of the result.
"""
from __future__ import annotations

import time

from .. import db
from ..config import get_settings
from ..evaluation.decision import DecisionInput, decide
from ..evaluation.metrics import compute_metrics
from ..evaluation.normalize import normalize_text
from ..imaging.features import extract_features
from ..imaging.pdf_utils import render_pdf_pages
from ..imaging.quality import assess
from ..matching.engine import match_document
from ..ocr.base import OCRResult
from ..ocr.factory import get_provider
from ..security import sanitize_error
from .masters import get_master, master_candidates
from .scans import get_scan, transcript_for_pdf
from .storage import abs_path, area, new_id

_provider_cache: dict = {}

# expected_master_id value for negative tests: the scanned document has no registered master.
NO_MASTER = "__NO_MASTER__"


def provider_for(requested: str | None = None):
    s = get_settings()
    key = requested or s.ocr_provider
    if key not in _provider_cache:
        _provider_cache[key] = get_provider(s, transcript_for_pdf, requested)
    return _provider_cache[key]


def reset_provider_cache() -> None:
    _provider_cache.clear()


def _prepare_mock_fallback(scan: dict, pdf, ablation: dict, review: float) -> str | None:
    """Mock OCR needs a transcript. For uploads with no known provenance, use the ground truth of
    the master chosen by the *visual-only* match (if confident enough). Returns that master id."""
    prov = dict(scan.get("provenance") or {})
    prov.pop("mock_transcript_from", None)
    if prov.get("source_master_id") or prov.get("transcript_path"):
        return None
    best = ablation.get("best_candidate_id")
    chosen = None
    if best and ablation["match_score"] >= review:
        m = get_master(best)
        if m and (m.get("ground_truth_text") or "").strip():
            chosen = best
    if chosen:
        prov["mock_transcript_from"] = chosen
    db.update("scans", "scan_id", scan["scan_id"], {"provenance": prov or None})
    return chosen


def run_scan_test(scan_id: str, expected_master_id: str | None = None, test_case_id: str | None = None,
                  provider: str | None = None, condition: str | None = None,
                  master_ids: list[str] | None = None) -> dict:
    s = get_settings()
    t0 = time.perf_counter()
    scan = get_scan(scan_id)
    if not scan:
        raise KeyError(scan_id)
    pdf = abs_path(scan["processed_pdf_path"])
    pages = render_pdf_pages(pdf, max_pages=s.app["max_pdf_pages"])
    t_feat = time.perf_counter()
    scan_feats = [extract_features(p) for p in pages]
    quality = assess(pages[0])
    feat_ms = (time.perf_counter() - t_feat) * 1000

    t_match = time.perf_counter()
    candidates = master_candidates(master_ids)
    ablation = match_document(scan_id, scan_feats, len(pages), None, candidates, s.matching, use_text=False)
    match_ms = (time.perf_counter() - t_match) * 1000

    ocr_dir = area("scans", scan_id, "ocr")
    mock_transcript_source = None
    try:
        prov = provider_for(provider)
        if prov.name == "mock":
            fallback = _prepare_mock_fallback(scan, pdf, ablation, s.matching.get("review_threshold", 0.8))
            known = (scan.get("provenance") or {}).get("source_master_id") or \
                (scan.get("provenance") or {}).get("transcript_path")
            mock_transcript_source = "known_provenance" if known else ("visual_match" if fallback else None)
        ocr: OCRResult = prov.process_document(str(pdf), scan.get("language") or "english", work_dir=str(ocr_dir))
    except Exception as e:  # provider construction / unexpected failure -> ERROR, never a crash
        ocr = OCRResult(provider=provider or "unknown", mode="ERROR", ok=False, error=sanitize_error(e))
    mock_mode = ocr.mode == "MOCK_MODE"
    if mock_transcript_source == "visual_match":
        ocr.warnings.append(f"MOCK_MODE: simulated OCR text is based on the visually matched master "
                            f"{ablation['best_candidate_id']}; accuracy figures are a simulation")

    t2 = time.perf_counter()
    if mock_transcript_source == "visual_match":
        # the simulated text came from the visual winner -> using it for matching would be circular
        match = ablation
    else:
        text_for_match = ocr.text if ocr.ok else None
        match = match_document(scan_id, scan_feats, len(pages), text_for_match, candidates, s.matching)
    match_ms += (time.perf_counter() - t2) * 1000

    # OCR accuracy is always measured against the *true* master when it is known
    # (test mode) so that OCR quality is reported independently of matching quality.
    if expected_master_id == NO_MASTER:
        reference_id = None
    else:
        reference_id = expected_master_id or (match["matched_master_id"] if match["status"] != "UNMATCHED" else None)
    reference = get_master(reference_id) if reference_id else None
    has_gt = bool(reference and ((reference.get("ground_truth_text") or "").strip() or reference.get("expected_fields")))
    metrics = None
    if ocr.ok and has_gt:
        metrics = compute_metrics(ocr.text, reference, s.decision["important_field_patterns"],
                                  s.decision.get("important_field_max_cer", 0.0), extracted_tables=ocr.tables)
    acc_metric = s.decision.get("accuracy_metric", "character_accuracy")
    decision = decide(DecisionInput(
        ocr_ok=ocr.ok, ocr_error=ocr.error, ocr_empty=ocr.ok and not normalize_text(ocr.text),
        match_score=match["match_score"], matched_master_id=match["best_candidate_id"],
        expected_master_id=expected_master_id,
        ocr_accuracy=getattr(metrics, acc_metric) if metrics else None,
        important_fields_failed=metrics.important_fields_failed if metrics else [],
        mock_mode=mock_mode, ground_truth_available=has_gt or reference is None), s.decision)
    total_ms = (time.perf_counter() - t0) * 1000

    expected_condition = condition or scan.get("source_condition")
    match_correct = None
    if expected_master_id == NO_MASTER:
        match_correct = match["status"] == "UNMATCHED"
    elif expected_master_id is not None:
        match_correct = match["best_candidate_id"] == expected_master_id and match["status"] != "UNMATCHED"
    m = metrics
    result_id = new_id("RES")
    summary = {
        "result_id": result_id,
        "test_id": test_case_id,
        "scan_id": scan_id,
        "master_id": reference_id,
        "expected_master_id": expected_master_id,
        "condition": expected_condition,
        "detected_condition": quality.detected_condition,
        "file_type": scan.get("file_type"),
        "language": scan.get("language"),
        # matching
        "matched_master_id": match["matched_master_id"],
        "best_candidate_id": match["best_candidate_id"],
        "match_score": match["match_score"],
        "match_status": match["status"],
        "confidence_level": match["confidence_level"],
        "match_correct": match_correct,
        "match_top1_correct": (match["best_candidate_id"] == expected_master_id
                               if expected_master_id not in (None, NO_MASTER) else None),
        "match_score_without_text": ablation["match_score"],
        "best_candidate_without_text": ablation["best_candidate_id"],
        # OCR recognition
        "character_accuracy": m.character_accuracy if m else None,
        "word_accuracy": m.word_accuracy if m else None,
        "character_error_rate": m.character_error_rate if m else None,
        "word_error_rate": m.word_error_rate if m else None,
        "missing_words": m.missing_words if m else None,
        "incorrect_words": m.incorrect_words if m else None,
        "extra_words": m.extra_words if m else None,
        "gt_coverage": m.gt_coverage if m else None,
        # layout
        "reading_order_accuracy": m.reading_order_accuracy if m else None,
        "table_accuracy": m.table_accuracy if m else None,
        # fields
        "field_accuracy": m.field_accuracy if m else None,
        "field_cer": m.field_cer if m else None,
        "important_fields_failed": m.important_fields_failed if m else [],
        # timing
        "processing_time_ms": round(total_ms, 1),
        "ocr_time_ms": ocr.processing_time_ms,
        "feature_time_ms": round(feat_ms, 1),
        "matching_time_ms": round(match_ms, 1),
        # outcome
        "ocr_provider": ocr.provider,
        "mock_transcript_source": mock_transcript_source,
        "masters_compared": len(candidates),
        "ocr_mode": ocr.mode,
        "ocr_ok": ocr.ok,
        "ocr_error": ocr.error,
        "adobe_api_status": ocr.api_status,
        "status": decision.status,
        "status_display": decision.display,
        "decision_rule": decision.rule,
        "decision_reason": decision.reason,
    }
    db.insert("results", {
        "result_id": result_id, "scan_id": scan_id, "test_case_id": test_case_id,
        "expected_master_id": expected_master_id, "matched_master_id": match["matched_master_id"],
        "status": decision.status, "ocr_mode": ocr.mode, "match_json": match,
        "ocr_json": {**ocr.to_dict(), "quality": quality.to_dict(), "ablation_match": {
            k: ablation[k] for k in ("match_score", "best_candidate_id", "status")}},
        "metrics_json": {**(m.to_dict() if m else {}), "summary": summary},
        "decision_json": decision.to_dict(), "condition": expected_condition,
        "detected_condition": quality.detected_condition, "ocr_text_raw": ocr.text,
        "ocr_text_normalized": normalize_text(ocr.text), "processing_time_ms": round(total_ms, 1),
        "created_at": db.now_iso(),
    })
    return summary


def get_result(result_id: str) -> dict | None:
    return db.fetch_one("SELECT * FROM results WHERE result_id=?", (result_id,))


def list_results(limit: int = 500) -> list[dict]:
    rows = db.fetch_all("SELECT metrics_json FROM results ORDER BY created_at DESC, rowid DESC LIMIT ?", (limit,))
    return [(r["metrics_json"] or {}).get("summary", {}) for r in rows]
