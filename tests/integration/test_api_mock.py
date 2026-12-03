"""Integration tests through the HTTP API in mock mode (no network, isolated storage)."""
import csv
import importlib
import io
import json

import pytest
from fastapi.testclient import TestClient

from tests.conftest import png_bytes, text_page

pytestmark = pytest.mark.integration


@pytest.fixture()
def client(prepared_data):
    import src.api.app as app_module

    importlib.reload(app_module)        # pick up the isolated settings
    with TestClient(app_module.app) as c:
        yield c


def register(client):
    r = client.post("/api/dataset/register")
    assert r.status_code == 200, r.text
    return r.json()


def test_health_reports_mock_mode(client):
    h = client.get("/api/health").json()
    assert h["ocr_mode"] == "MOCK_MODE" and h["adobe_configured"] is False
    assert "ADOBE_CLIENT_SECRET" in h["missing_env_vars"]     # names of missing variables only


def test_credentials_never_returned(client, monkeypatch):
    monkeypatch.setenv("ADOBE_CLIENT_ID", "cid-value-should-not-leak")
    monkeypatch.setenv("ADOBE_CLIENT_SECRET", "fake-secret-value-should-not-leak")
    body = client.get("/api/health").text
    assert "should-not-leak" not in body


def test_master_upload_with_ground_truth_file(client):
    img = png_bytes(text_page(["CLASS HANDOUT", "Week 3: decision tables", "Quiz on 03/12/2026"]))
    gt = json.dumps({"ground_truth_text": "CLASS HANDOUT\nWeek 3: decision tables\nQuiz on 03/12/2026",
                     "fields": {"quiz_date": "03/12/2026"}}).encode()
    r = client.post("/api/masters", data={"document_name": "Week 3 handout", "document_type": "handout",
                                          "language": "english", "master_id": "HANDOUT_W3"},
                    files={"file": ("handout.png", img, "image/png"),
                           "ground_truth_file": ("gt.json", gt, "application/json")})
    assert r.status_code == 200, r.text
    m = r.json()
    assert m["master_id"] == "HANDOUT_W3" and m["page_count"] == 1 and m["gt_coverage"] == "full_page"
    assert m["expected_fields"][0]["key"] == "quiz_date"
    assert "original_file_path" not in m and "features" not in m          # no server paths in responses
    # never overwrite an existing master
    dup = client.post("/api/masters", data={"document_name": "x", "document_type": "handout", "master_id": "HANDOUT_W3"},
                      files={"file": ("h.png", img, "image/png")})
    assert dup.status_code == 400 and "never overwritten" in dup.json()["error"]
    assert client.get("/api/masters/HANDOUT_W3/image").status_code == 200


def test_master_upload_manual_text_and_validation(client):
    img = png_bytes(text_page(["hello"]))
    ok = client.post("/api/masters", data={"document_name": "n", "document_type": "form", "ground_truth_text": "hello"},
                     files={"file": ("a.png", img, "image/png")})
    assert ok.status_code == 200 and ok.json()["ground_truth_text"] == "hello"
    bad_type = client.post("/api/masters", data={"document_name": "n", "document_type": "novel"},
                           files={"file": ("a.png", img, "image/png")})
    assert bad_type.status_code == 400
    exe = client.post("/api/masters", data={"document_name": "n", "document_type": "form"},
                      files={"file": ("evil.exe", b"MZ\x90\x00", "application/octet-stream")})
    assert exe.status_code == 400 and "Unsupported" in exe.json()["error"]
    spoof = client.post("/api/masters", data={"document_name": "n", "document_type": "form"},
                        files={"file": ("fake.pdf", img, "application/pdf")})
    assert spoof.status_code == 400 and "does not match" in spoof.json()["error"]


def test_scan_upload_converts_image_to_pdf(client, isolated):
    img = png_bytes(text_page(["scanned page"]))
    r = client.post("/api/scans", data={"language": "english"},
                    files={"file": ("../../etc/scan 1.png", img, "image/png")})
    assert r.status_code == 200, r.text
    sc = r.json()
    assert sc["original_filename"] == "scan_1.png" and sc["file_type"] == "png" and sc["page_count"] == 1
    assert len(sc["file_hash"]) == 64
    folder = isolated / "storage" / "scans" / sc["scan_id"]
    assert (folder / "original" / "scan_1.png").read_bytes() == img        # original kept untouched
    assert (folder / "processed" / "document.pdf").read_bytes().startswith(b"%PDF")


def test_mock_ocr_end_to_end_matching(client, prepared_data):
    register(client)
    scan_file = prepared_data / "scanned" / "SYN_BANK_001" / "skew.png"
    r = client.post("/api/test/upload-and-run", data={"language": "english", "expected_master_id": "SYN_BANK_001"},
                    files={"file": ("photo_of_letter.png", scan_file.read_bytes(), "image/png")})
    assert r.status_code == 200, r.text
    res = r.json()
    assert res["ocr_mode"] == "MOCK_MODE" and res["status_display"].endswith("(MOCK_MODE)")
    assert res["matched_master_id"] == "SYN_BANK_001" and res["match_status"] == "MATCHED"
    assert res["match_score"] >= 0.9 and res["match_top1_correct"] is True
    assert res["character_accuracy"] > 0.85 and res["status"] in ("PASS", "WARNING", "FAIL")
    assert res["detected_condition"] == "skew"
    comp = client.get(f"/api/results/{res['result_id']}/comparison").json()
    assert comp["ocr_text"] and comp["ground_truth_text"] and comp["diff"]
    assert comp["master_image"].endswith("/image")
    scans = client.get("/api/masters/SYN_BANK_001/scans").json()
    assert any(s["scan_id"] == res["scan_id"] for s in scans)


def test_unknown_upload_in_mock_mode_is_error_not_fake(client):
    register(client)
    img = png_bytes(text_page(["a document the mock has never seen", "with some text"]))
    res = client.post("/api/test/upload-and-run", data={"language": "english"},
                      files={"file": ("new.png", img, "image/png")}).json()
    assert res["status"] == "ERROR" and res["decision_rule"] == "R1"
    assert "no transcript" in res["ocr_error"]


def test_generate_run_and_report(client, isolated):
    register(client)
    gen = client.post("/api/testcases/generate").json()
    assert gen["generated"] == 9        # 3 masters x (clean + skew + wrinkled)
    from src.testing.runner import run_test_cases
    out = run_test_cases(limit=5)
    assert len(out) == 5 and all(o["ocr_mode"] == "MOCK_MODE" for o in out)
    tcs = client.get("/api/testcases").json()
    assert sum(t["status"] != "NOT_RUN" for t in tcs) == 5
    cov = client.get("/api/coverage").json()
    assert cov["test_cases_executed"] == 5 and cov["ocr_mode"] == "MOCK_MODE"
    csv_text = client.get("/api/reports/export?format=csv").text
    rows = list(csv.DictReader(io.StringIO(csv_text)))
    assert len(rows) == 5 and {"test_case_id", "expected_result", "actual_result", "status"} <= set(rows[0])
    js = client.get("/api/reports/export?format=json").json()
    assert len(js["test_cases"]) == 5 and "coverage" in js
    pdf = client.get("/api/reports/export?format=pdf")
    assert pdf.status_code == 200 and pdf.content.startswith(b"%PDF")
    assert client.get("/api/reports/export?format=exe").status_code == 422


def test_security_headers_and_errors(client):
    r = client.get("/api/health")
    assert r.headers["X-Content-Type-Options"] == "nosniff"
    assert "script-src 'self'" in r.headers["Content-Security-Policy"]
    assert client.get("/api/results/RES_NOPE").status_code == 404
    assert client.get("/").status_code == 200
