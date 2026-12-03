"""Execute generated test cases through the real upload + pipeline code path."""
from __future__ import annotations

from pathlib import Path
from typing import Callable

from .. import db
from ..config import get_settings
from ..imaging.pdf_utils import images_to_pdf, load_image_pages
from ..services.pipeline import run_scan_test
from ..services.scans import provenance_for_manifest_row, upload_scan
from ..services.storage import temp_dir
from .generator import expectation_met, list_test_cases


def materialise(src: Path, file_type: str, out_dir: Path) -> Path:
    """Write the test image in the upload format chosen for this test case."""
    if src.suffix.lower().lstrip(".") == file_type:
        return src
    pages = load_image_pages(src)
    out = out_dir / f"{src.stem}.{file_type}"
    if file_type == "pdf":
        images_to_pdf(pages, out)
    elif file_type in ("jpg", "jpeg"):
        pages[0].save(out, format="JPEG", quality=90, dpi=(150, 150))
    elif file_type in ("tif", "tiff"):
        pages[0].convert("L").save(out, format="TIFF", compression="tiff_deflate", dpi=(150, 150))
    else:
        pages[0].save(out, format="PNG", dpi=(150, 150))
    return out


def run_test_case(tc: dict, provider: str | None = None) -> dict:
    s = get_settings()
    src = s.root / tc["scanned_file"]
    with temp_dir() as tmp:          # temporary conversions are always cleaned up
        path = materialise(src, tc.get("file_type") or "png", tmp)
        prov = provenance_for_manifest_row({
            "master_id": tc["master_id"], "condition": tc["condition"], "test_id": tc["test_case_id"],
            "file_path": tc["scanned_file"],
            "split": "holdout" if tc["category"] == "negative_unregistered" else "test",
            "ground_truth_path": str(Path(tc["scanned_file"]).with_suffix(".json"))})
        scan = upload_scan(file_bytes=path.read_bytes(), filename=path.name, language=tc["language"],
                           source_condition=tc["condition"], provenance=prov)
    result = run_scan_test(scan["scan_id"], expected_master_id=tc["expected_master_id"],
                           test_case_id=tc["test_case_id"], provider=provider, condition=tc["condition"])
    status = expectation_met(tc["expected_result"], result["status"])
    db.update("test_cases", "test_case_id", tc["test_case_id"], {
        "actual_result": result["status"], "status": status, "last_result_id": result["result_id"],
        "updated_at": db.now_iso()})
    return {**result, "expected_result": tc["expected_result"], "validation": status,
            "category": tc["category"], "document_type": tc["document_type"]}


def run_test_cases(limit: int | None = None, provider: str | None = None, only_not_run: bool = False,
                   progress: Callable[[int, int, dict], None] | None = None, **filters) -> list[dict]:
    cases = list_test_cases(**filters)
    if only_not_run:
        cases = [c for c in cases if c["status"] == "NOT_RUN"]
    if limit:
        cases = cases[:limit]
    out = []
    for i, tc in enumerate(cases, 1):
        r = run_test_case(tc, provider)
        out.append(r)
        if progress:
            progress(i, len(cases), r)
    return out

