"""Deliverable 3 dashboard API: reads the Adobe Scan (Android) automation folder."""
import csv
import importlib

import pytest
from fastapi.testclient import TestClient
from PIL import Image

pytestmark = pytest.mark.integration


def _write_csv(path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)


@pytest.fixture()
def d3(isolated, tmp_path, monkeypatch):
    root = tmp_path / "d3"
    s = root / "documents"
    (s / "images").mkdir(parents=True)
    (s / "ground_truth").mkdir()
    (s / "scans_text").mkdir()
    Image.new("RGB", (20, 20), "white").save(s / "images" / "TC-DH-01_p01.jpg")
    (s / "ground_truth" / "HP.txt").write_text("HP Edge AI SJSUHack\nThe Challenge\n")
    (s / "scans_text" / "TC-DH-01_p01_adobe.txt").write_text("HP Edge Al SJSUHack\nThe Challenge\n")
    _write_csv(s / "test_cases.csv", [
        {"test_id": "TC-DH-01", "base_test_case": "TC-DH", "document": "HP handout", "augmentation": "none",
         "augmentation_models": "", "image": "images/TC-DH-01_p01.jpg", "ground_truth": "ground_truth/HP.txt",
         "input_leaves": "Single-column handout; Body text", "context_leaves": "Page fills frame; Flat",
         "feature_checked": "Body text", "decision_rule": "Docs R1", "expected": "CA >= 95%"},
        {"test_id": "TC-DH-02", "base_test_case": "TC-DH", "document": "HP handout", "augmentation": "blur",
         "augmentation_models": "out-of-focus capture", "image": "../../etc/passwd", "ground_truth": "ground_truth/HP.txt",
         "input_leaves": "", "context_leaves": "Out of focus", "feature_checked": "Body text",
         "decision_rule": "Context R7", "expected": "CA >= 95%"}])
    _write_csv(s / "results" / "results.csv", [
        {"test_id": "TC-DH-01", "base_case": "TC-DH", "augmentation": "none", "rule": "Docs R1", "target_ca": "96.0",
         "exact_ok": "1", "exact_total": "2", "result": "Fail", "severity": "High", "notes": "", "changed_vs_previous": ""}])
    monkeypatch.setenv("OCRTEST_D3_DIR", str(root))
    import src.api.app as app_module

    importlib.reload(app_module)
    with TestClient(app_module.app) as c:
        yield c


def test_overview_and_suite(d3):
    ov = d3.get("/api/d3").json()
    assert ov["available"] and ov["suites"]["documents"] == {**ov["suites"]["documents"], "cases": 2, "scored": 1, "pass": 0}
    assert ov["suites"]["websites"]["cases"] == 0        # missing suite files are simply empty
    d = d3.get("/api/d3/documents").json()
    assert d["totals"]["scored"] == 1 and d["totals"]["severity"]["High"] == 1
    assert d["totals"]["exact_ok"] == 1 and d["totals"]["exact_total"] == 2
    assert d["aggregates"]["by_context_leaf"]["Flat"]["cases"] == 1
    assert [c["scored"] for c in d["cases"]] == [True, False]
    assert "/" not in d["cases"][0]["image"]             # no paths in responses
    assert d3.get("/api/d3/nope").status_code == 404


def test_image_and_text(d3):
    r = d3.get("/api/d3/documents/cases/TC-DH-01/image")
    assert r.status_code == 200 and r.headers["content-type"] == "image/jpeg"
    assert d3.get("/api/d3/documents/cases/TC-DH-02/image").status_code == 404   # path outside the suite
    assert d3.get("/api/d3/documents/cases/TC-XX/image").status_code == 404
    t = d3.get("/api/d3/documents/cases/TC-DH-01/text").json()
    assert t["ocr_text"].startswith("HP Edge Al") and any(x["op"] == "replace" for x in t["diff"])
