"""Upload & Compare workspace.

Users upload documents as either MASTER (reference originals) or TEST (scans to
check). "Compare all" runs every test document through the full pipeline against
the masters, and ``result_details`` assembles everything the report shows: verdict,
accuracy, input model, matching context, field checks, comparison and timings.
"""
from __future__ import annotations

from pathlib import Path

from .. import db
from ..config import adobe_credentials_present, get_settings
from ..evaluation.diff import word_diff
from ..imaging.pdf_utils import image_file_to_pdf
from ..security import IMAGE_EXTENSIONS, ValidationError, file_extension
from . import masters as master_svc
from . import scans as scan_svc
from .pipeline import get_result, run_scan_test
from .storage import new_id, temp_dir

ROLES = ("master", "test")


def _derive_gt_with_adobe(file_bytes: bytes, filename: str) -> dict:
    """Optional: OCR the master with Adobe to obtain (unverified) ground truth."""
    from ..ocr.adobe import AdobeOCRProvider

    s = get_settings()
    with temp_dir() as tmp:
        src = tmp / ("master." + file_extension(filename))
        src.write_bytes(file_bytes)
        pdf = src if src.suffix == ".pdf" else image_file_to_pdf(src, tmp / "master.pdf")
        res = AdobeOCRProvider(s.adobe, s.ocr.get("adobe_locale", {})).process_document(str(pdf), "en", str(tmp))
    if not res.ok or not res.text.strip():
        raise ValidationError(f"Adobe OCR could not read the master: {res.error or 'no text'}")
    return {"ground_truth_text": res.text, "fields": [], "gt_coverage": "full_page", "gt_source": "adobe_ocr_unverified"}


def add_master(*, file_bytes: bytes, filename: str, document_name: str | None, document_type: str, language: str,
               ground_truth: dict | None = None, derive_gt_with_ocr: bool = False) -> dict:
    warnings = []
    if not ground_truth and derive_gt_with_ocr:
        if adobe_credentials_present():
            ground_truth = _derive_gt_with_adobe(file_bytes, filename)
            warnings.append("Ground truth was produced by Adobe OCR and is unverified; review it before trusting scores.")
        else:
            warnings.append("Ground truth from OCR needs Adobe credentials; master registered without it.")
    name = (document_name or Path(filename).stem or "Master document")[:200]
    m = master_svc.register_master(file_bytes=file_bytes, filename=filename, document_name=name,
                                   document_type=document_type, language=language, ground_truth=ground_truth)
    gt_source = (m.get("layout_metadata") or {}).get("gt_source")
    if gt_source == "none":
        warnings.append("No ground truth: test documents matched to this master get matching results but no OCR "
                        "accuracy. Add text, a .txt/.json file, or upload the master as a text PDF.")
    item_id = new_id("WS")
    db.insert("workspace_items", {"item_id": item_id, "role": "master", "ref_id": m["master_id"],
                                  "filename": filename, "created_at": db.now_iso()})
    return {"item_id": item_id, "role": "master", "master_id": m["master_id"], "document_name": m["document_name"],
            "gt_source": gt_source, "warnings": warnings}


def add_test(*, file_bytes: bytes, filename: str, language: str, source_condition: str | None = None,
             expected_master_id: str | None = None) -> dict:
    if expected_master_id and not master_svc.get_master(expected_master_id):
        raise ValidationError("expected master is not registered")
    sc = scan_svc.upload_scan(file_bytes=file_bytes, filename=filename, language=language,
                              source_condition=source_condition)
    item_id = new_id("WS")
    db.insert("workspace_items", {"item_id": item_id, "role": "test", "ref_id": sc["scan_id"], "filename": filename,
                                  "expected_master_id": expected_master_id, "created_at": db.now_iso()})
    return {"item_id": item_id, "role": "test", "scan_id": sc["scan_id"], "filename": sc["original_filename"],
            "warnings": []}


def list_workspace() -> dict:
    items = db.fetch_all("SELECT * FROM workspace_items ORDER BY created_at, rowid")
    masters, tests = [], []
    for it in items:
        if it["role"] == "master":
            m = master_svc.get_master(it["ref_id"])
            if not m:
                continue
            masters.append({"item_id": it["item_id"], "master_id": m["master_id"], "filename": it["filename"],
                            "document_name": m["document_name"], "document_type": m["document_type"],
                            "language": m["language"], "page_count": m["page_count"],
                            "gt_source": (m.get("layout_metadata") or {}).get("gt_source"),
                            "gt_words": len((m.get("ground_truth_text") or "").split()),
                            "field_count": len(m.get("expected_fields") or []), "created_at": it["created_at"]})
        else:
            sc = scan_svc.get_scan(it["ref_id"])
            if not sc:
                continue
            res = get_result(it["last_result_id"]) if it["last_result_id"] else None
            summary = ((res or {}).get("metrics_json") or {}).get("summary") if res else None
            tests.append({"item_id": it["item_id"], "scan_id": sc["scan_id"], "filename": sc["original_filename"],
                          "file_type": sc["file_type"], "language": sc["language"], "page_count": sc["page_count"],
                          "expected_master_id": it["expected_master_id"], "created_at": it["created_at"],
                          "compared": bool(summary), "result": summary})
    total_masters = db.fetch_one("SELECT COUNT(*) n FROM masters")["n"]
    return {"masters": masters, "tests": tests, "registered_masters_total": total_masters}


def remove_item(item_id: str) -> None:
    """Remove from the workspace list only; stored files and results are kept."""
    if not db.fetch_one("SELECT item_id FROM workspace_items WHERE item_id=?", (item_id,)):
        raise KeyError(item_id)
    db.execute("DELETE FROM workspace_items WHERE item_id=?", (item_id,))


def compare_all(provider: str | None = None, recompare: bool = False, scope: str = "all",
                progress=None) -> list[dict]:
    """Run every (not yet compared) test document against the masters.
    scope = "all" (every registered master) or "workspace" (only masters uploaded here)."""
    if scope not in ("all", "workspace"):
        raise ValidationError("scope must be 'all' or 'workspace'")
    items = db.fetch_all("SELECT * FROM workspace_items WHERE role='test' ORDER BY created_at, rowid")
    todo = [i for i in items if recompare or not i["last_result_id"]]
    master_ids = None
    if scope == "workspace":
        master_ids = [r["ref_id"] for r in db.fetch_all("SELECT ref_id FROM workspace_items WHERE role='master'")]
        if not master_ids:
            raise ValidationError("No master documents uploaded in the workspace yet")
    out = []
    for n, it in enumerate(todo, 1):
        r = run_scan_test(it["ref_id"], expected_master_id=it["expected_master_id"] or None, provider=provider,
                          master_ids=master_ids)
        db.update("workspace_items", "item_id", it["item_id"], {"last_result_id": r["result_id"]})
        out.append(r)
        if progress:
            progress(n, len(todo), r)
    return out


# ----------------------------------------------------------------------------- report assembly

def result_details(result_id: str) -> dict:
    r = get_result(result_id)
    if not r:
        raise KeyError(result_id)
    s = get_settings()
    metrics = r.get("metrics_json") or {}
    summary = metrics.get("summary") or {}
    ocr = r.get("ocr_json") or {}
    match = r.get("match_json") or {}
    scan = scan_svc.get_scan(r["scan_id"]) or {}
    ref_id = summary.get("master_id")
    master = master_svc.get_master(ref_id) if ref_id else None
    gt_text = (master or {}).get("ground_truth_text") or ""
    ocr_text = r.get("ocr_text_raw") or ""
    quality = ocr.get("quality") or {}

    accuracy = {k: summary.get(k) for k in (
        "character_accuracy", "word_accuracy", "character_error_rate", "word_error_rate", "missing_words",
        "incorrect_words", "extra_words", "field_accuracy", "field_cer", "reading_order_accuracy", "table_accuracy",
        "gt_coverage")}
    accuracy.update({"reference_words": metrics.get("reference_words"), "reference_chars": metrics.get("reference_chars"),
                     "fields_total": metrics.get("fields_total"), "fields_correct": metrics.get("fields_correct"),
                     "important_fields_failed": summary.get("important_fields_failed") or [],
                     "table_method": metrics.get("table_method"),
                     "not_computed_reason": None if summary.get("character_accuracy") is not None else _why_no_accuracy(
                         summary, master)})

    input_model = {
        "test_document": {
            "scan_id": scan.get("scan_id"), "filename": scan.get("original_filename"), "file_type": scan.get("file_type"),
            "page_count": scan.get("page_count"), "sha256": scan.get("file_hash"), "uploaded": scan.get("upload_time"),
            "language": scan.get("language"), "declared_condition": scan.get("source_condition"),
            "detected_condition": quality.get("detected_condition"),
            "converted_to_pdf": scan.get("file_type") in IMAGE_EXTENSIONS,
        },
        "image_quality": quality,
        "reference_master": None if not master else {
            "master_id": master["master_id"], "document_name": master["document_name"],
            "document_type": master["document_type"], "language": master["language"], "script": master.get("script"),
            "page_count": master["page_count"], "gt_coverage": master.get("gt_coverage"),
            "gt_source": (master.get("layout_metadata") or {}).get("gt_source"),
            "gt_words": len(gt_text.split()), "field_count": len(master.get("expected_fields") or []),
            "chosen_because": "expected master supplied" if summary.get("expected_master_id") else "best match",
        },
        "ocr": {
            "provider": ocr.get("provider"), "mode": ocr.get("mode"), "ok": ocr.get("ok"),
            "language_requested": ocr.get("language_requested"), "locale_used": ocr.get("locale_used"),
            "text_source": ocr.get("text_source"), "page_count": ocr.get("page_count"),
            "blocks": ocr.get("blocks"), "tables": ocr.get("tables"), "warnings": ocr.get("warnings") or [],
            "error": ocr.get("error"), "api_status": ocr.get("api_status") or [],
            "mock_transcript_source": summary.get("mock_transcript_source"),
            "mock_details": {k: v for k, v in (ocr.get("details") or {}).items() if k != "quality"},
        },
        "configuration": {
            "matching_weights": {k: s.matching.get(k) for k in ("w_text", "w_visual", "w_layout", "w_page_count")},
            "matching_thresholds": {"matched": s.matching.get("matched_threshold"),
                                    "review": s.matching.get("review_threshold")},
            "signal_rescaling": {k: s.matching.get(k) for k in (
                "text_floor", "text_ceiling", "visual_floor", "visual_ceiling", "layout_floor", "layout_ceiling")},
            "decision_thresholds": {"pass": s.decision.get("pass_accuracy"), "warning": s.decision.get("warning_accuracy"),
                                    "review_match_confidence": s.decision.get("review_match_confidence")},
            "accuracy_metric": s.decision.get("accuracy_metric"),
            "important_field_patterns": s.decision.get("important_field_patterns"),
            "masters_compared": summary.get("masters_compared"),
        },
    }

    matching_context = {
        "status": match.get("status"), "match_score": match.get("match_score"),
        "confidence_level": match.get("confidence_level"), "matched_master_id": match.get("matched_master_id"),
        "best_candidate_id": match.get("best_candidate_id"), "margin_to_second": match.get("margin_to_second"),
        "text_signal_used": match.get("text_signal_used"),
        "formula": "score = w_text*text + w_visual*visual + w_layout*layout + w_page_count*page_count",
        "candidates": match.get("candidate_documents") or [],
        "visual_only": ocr.get("ablation_match"),
        "expected_master_id": summary.get("expected_master_id"), "match_correct": summary.get("match_correct"),
    }

    return {
        "result_id": result_id,
        "verdict": {"status": summary.get("status"), "display": summary.get("status_display"),
                    "rule": summary.get("decision_rule"), "reason": summary.get("decision_reason"),
                    "ocr_mode": summary.get("ocr_mode")},
        "accuracy": accuracy,
        "input_model": input_model,
        "matching_context": matching_context,
        "fields": metrics.get("fields") or [],
        "comparison": {
            "master_image": f"/api/masters/{ref_id}/image" if master else None,
            "scan_image": f"/api/scans/{r['scan_id']}/image",
            "ground_truth_text": gt_text, "ocr_text": ocr_text,
            "diff": word_diff(gt_text, ocr_text) if gt_text and ocr_text else [],
        },
        "timings": {k: summary.get(k) for k in ("processing_time_ms", "ocr_time_ms", "feature_time_ms",
                                                 "matching_time_ms")},
        "summary": summary,
    }


def _why_no_accuracy(summary: dict, master: dict | None) -> str:
    if not summary.get("ocr_ok"):
        return f"OCR did not run successfully: {summary.get('ocr_error') or 'unknown error'}"
    if not master:
        return "No master was accepted (match confidence below the review threshold), so there is no ground truth."
    if not (master.get("ground_truth_text") or master.get("expected_fields")):
        return f"Master {master['master_id']} has no ground truth to compare with."
    return "Accuracy could not be computed."

