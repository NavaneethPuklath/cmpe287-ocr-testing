"""Automatic test-case generation from the dataset manifest.

Test model
----------
Every prepared image becomes one test case. Its *category* determines the oracle
(expected result):

  positive               scan of a registered master          -> PASS|WARNING (requirement:
                                                                 correct master and OCR >= 85%)
  negative_unregistered  scan of a document with no master     -> REVIEW_REQUIRED (must not accept)
  field_validation       printed field differs from the master -> FAIL (rule R5)
  ocr_failure            blank / over-exposed scan             -> FAIL (rule R2)

The upload file type is varied deterministically by condition (fax -> TIFF,
low light -> JPEG phone photo, photocopy -> scanned PDF, otherwise PNG) so that
every accepted input format is exercised.
"""
from __future__ import annotations

import csv
import json
from pathlib import Path

from .. import db
from ..config import get_settings
from ..dataset.manifest import read_manifest
from ..services.pipeline import NO_MASTER

FILE_TYPE_BY_CONDITION = {"fax": "tiff", "low_light": "jpg", "photocopy": "pdf"}
EXPECTED_BY_CATEGORY = {
    "positive": "PASS|WARNING",
    "negative_unregistered": "REVIEW_REQUIRED",
    "field_validation": "FAIL",
    "ocr_failure": "FAIL",
}
TEST_CASE_COLUMNS = ["test_case_id", "master_id", "scanned_file", "document_type", "language", "condition",
                     "expected_master_id", "expected_fields", "expected_result", "actual_result", "status",
                     "category", "file_type", "script"]


def category_for(row: dict) -> str:
    if row["split"] == "holdout":
        return "negative_unregistered"
    if row["condition"] == "tampered_field":
        return "field_validation"
    if row["condition"] == "overexposed":
        return "ocr_failure"
    return "positive"


def generate_test_cases(manifest_path: Path | None = None, out_csv: Path | None = None,
                        registered_masters: set[str] | None = None) -> list[dict]:
    s = get_settings()
    manifest_path = manifest_path or s.data_dir / "manifest.csv"
    rows = read_manifest(manifest_path)
    if registered_masters is None:
        registered_masters = {r["master_id"] for r in db.fetch_all("SELECT master_id FROM masters")}
    cases = []
    for r in rows:
        cat = category_for(r)
        if cat != "negative_unregistered" and r["master_id"] not in registered_masters:
            continue  # master not registered -> cannot be a positive test
        expected_master = NO_MASTER if cat == "negative_unregistered" else r["master_id"]
        cases.append({
            "test_case_id": f"TC__{r['test_id']}",
            "master_id": r["master_id"],
            "scanned_file": r["file_path"],
            "document_type": r["document_type"],
            "language": r["language"],
            "script": r["script"],
            "condition": r["condition"],
            "category": cat,
            "file_type": FILE_TYPE_BY_CONDITION.get(r["condition"], "png"),
            "expected_master_id": expected_master,
            "expected_fields": json.loads(r["expected_fields"] or "{}"),
            "expected_result": EXPECTED_BY_CATEGORY[cat],
            "actual_result": None,
            "status": "NOT_RUN",
        })
    for c in cases:
        existing = db.fetch_one("SELECT actual_result, status, last_result_id FROM test_cases WHERE test_case_id=?",
                                (c["test_case_id"],))
        if existing:   # keep previous execution outcome when regenerating
            c.update({k: existing[k] for k in ("actual_result", "status") if existing[k]})
            c["last_result_id"] = existing["last_result_id"]
        db.insert("test_cases", {**c, "updated_at": db.now_iso()}, replace=True)
    out_csv = out_csv or s.data_dir / "manifests" / "test_manifest.csv"
    write_test_manifest(cases, out_csv)
    return cases


def write_test_manifest(cases: list[dict], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=TEST_CASE_COLUMNS, extrasaction="ignore")
        w.writeheader()
        for c in cases:
            w.writerow({**c, "expected_fields": json.dumps(c["expected_fields"], ensure_ascii=False)})


def list_test_cases(**filters) -> list[dict]:
    sql = "SELECT * FROM test_cases"
    where, params = [], []
    for k in ("document_type", "condition", "language", "category", "status"):
        if filters.get(k):
            where.append(f"{k}=?")
            params.append(filters[k])
    if where:
        sql += " WHERE " + " AND ".join(where)
    return db.fetch_all(sql + " ORDER BY test_case_id", params)


def expectation_met(expected: str, actual: str | None) -> str:
    if actual is None:
        return "NOT_RUN"
    return "MET" if actual in expected.split("|") else "NOT_MET"
