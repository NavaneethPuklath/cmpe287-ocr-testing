"""Scanned-document upload. Keeps the original upload and the processed PDF separately."""
from __future__ import annotations

import json
import shutil
from functools import lru_cache
from pathlib import Path

from .. import db
from ..config import get_settings
from ..dataset.manifest import read_manifest
from ..dataset.taxonomy import normalize_language
from ..imaging.pdf_utils import image_file_to_pdf, pdf_page_count, render_pdf_pages
from ..security import IMAGE_EXTENSIONS, ValidationError, safe_filename, sha256_bytes, sha256_file, validate_upload
from .storage import abs_path, area, new_id, rel, write_once


@lru_cache(maxsize=1)
def known_file_index() -> dict[str, dict]:
    """sha256 -> provenance for every prepared dataset/test image. Used ONLY to give the
    mock OCR a transcript and to evaluate results; the matcher never receives it."""
    s = get_settings()
    man = s.data_dir / "manifest.csv"
    idx: dict[str, dict] = {}
    if not man.exists():
        return idx
    for r in read_manifest(man):
        p = s.root / r["file_path"]
        if p.exists():
            idx[sha256_file(p)] = provenance_for_manifest_row(r)
    return idx


def provenance_for_manifest_row(r: dict) -> dict:
    s = get_settings()
    prov = {"source_master_id": r["master_id"], "condition": r["condition"], "split": r["split"],
            "test_id": r["test_id"]}
    meta = (s.root / r["file_path"]).with_suffix(".json")
    if meta.exists() and r["condition"] != "clean":
        m = json.loads(meta.read_text())
        if m.get("transcript"):
            prov["transcript_path"] = rel(meta)
    if r["split"] == "holdout":
        prov["transcript_path"] = r["ground_truth_path"]
    return prov


def upload_scan(*, file_bytes: bytes, filename: str, language: str = "english", source_condition: str | None = None,
                provenance: dict | None = None) -> dict:
    s = get_settings()
    ext = validate_upload(filename, file_bytes, s.app["allowed_extensions"], s.app["max_upload_mb"])
    scan_id = new_id("SCAN")
    folder = area("scans", scan_id)
    name = safe_filename(filename, default=f"scan.{ext}")
    original = write_once(folder / "original" / name, file_bytes)
    processed = folder / "processed" / "document.pdf"
    processed.parent.mkdir(parents=True, exist_ok=True)
    try:
        if ext in IMAGE_EXTENSIONS:
            image_file_to_pdf(original, processed)          # images are converted before OCR
        else:
            shutil.copyfile(original, processed)
        pages = pdf_page_count(processed)
    except Exception as e:  # corrupt / unreadable input
        shutil.rmtree(folder, ignore_errors=True)
        raise ValidationError("The file could not be read as a document") from e
    if pages < 1 or pages > s.app["max_pdf_pages"]:
        shutil.rmtree(folder, ignore_errors=True)
        raise ValidationError(f"Document must have 1-{s.app['max_pdf_pages']} pages")
    first = render_pdf_pages(processed, max_pages=1)[0]
    page_img = folder / "processed" / "page_1.png"
    first.save(page_img)
    file_hash = sha256_bytes(file_bytes)
    if provenance is None:
        provenance = known_file_index().get(file_hash)
    row = {
        "scan_id": scan_id, "original_filename": name, "file_path": rel(original), "processed_pdf_path": rel(processed),
        "page_image_path": rel(page_img), "file_hash": file_hash, "file_type": ext, "page_count": pages,
        "upload_time": db.now_iso(), "source_condition": source_condition or (provenance or {}).get("condition"),
        "language": normalize_language(language), "provenance": provenance,
    }
    db.insert("scans", row)
    return get_scan(scan_id)


def get_scan(scan_id: str) -> dict | None:
    return db.fetch_one("SELECT * FROM scans WHERE scan_id=?", (scan_id,))


def public_scan(sc: dict) -> dict:
    keep = ("scan_id", "original_filename", "file_hash", "file_type", "page_count", "upload_time",
            "source_condition", "language")
    return {k: sc.get(k) for k in keep}


def transcript_for_pdf(pdf_path: str) -> dict | None:
    """Mock-OCR transcript resolver: processed PDF -> scan -> provenance -> ground truth."""
    stored = rel(pdf_path)
    sc = db.fetch_one("SELECT provenance FROM scans WHERE processed_pdf_path=?", (stored,))
    prov = (sc or {}).get("provenance") or {}
    if prov.get("transcript_path"):
        p = abs_path(prov["transcript_path"])
        if p and p.exists():
            meta = json.loads(p.read_text())
            t = meta.get("transcript") or meta
            master = db.fetch_one("SELECT script, gt_coverage FROM masters WHERE master_id=?",
                                  (prov.get("source_master_id"),)) or {}
            return {"ground_truth_text": t.get("ground_truth_text", ""), "layout_metadata": t.get("layout_metadata", {}),
                    "gt_coverage": t.get("gt_coverage") or master.get("gt_coverage") or "full_page",
                    "script": meta.get("script") or master.get("script")}
    # known provenance (dataset/test files) first; otherwise the master chosen by the
    # pipeline's visual-only match for mock simulation (flagged in the result)
    mid = prov.get("source_master_id") or prov.get("mock_transcript_from")
    if not mid:
        return None
    return db.fetch_one("SELECT ground_truth_text, layout_metadata, gt_coverage, script FROM masters WHERE master_id=?",
                        (mid,))


def scans_for_master(master_id: str) -> list[dict]:
    rows = db.fetch_all("SELECT DISTINCT s.scan_id, s.original_filename, s.source_condition, s.upload_time, "
                        "r.status, r.match_json FROM scans s LEFT JOIN results r ON r.scan_id = s.scan_id "
                        "WHERE r.matched_master_id=? OR r.expected_master_id=? ORDER BY s.upload_time DESC",
                        (master_id, master_id))
    for r in rows:
        mj = r.pop("match_json") or {}
        r["match_score"] = mj.get("match_score")
    return rows

