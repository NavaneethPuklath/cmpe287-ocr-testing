"""OCR providers without network: the Adobe REST flow is exercised against an
httpx.MockTransport, so no Adobe transactions are consumed."""
import json

import httpx
import pymupdf

from src.imaging.pdf_utils import images_to_pdf
from src.ocr.adobe import AdobeOCRProvider, parse_extract
from src.ocr.mock import MockOCRProvider, corrupt_text
from tests.conftest import text_page


def make_pdf(tmp_path, blank=False):
    img = text_page([] if blank else ["Account Number 1234-5678", "Closing Balance $10.00"])
    return images_to_pdf([img], tmp_path / "scan.pdf")


def searchable_pdf_bytes(text):
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((72, 72), text)
    return doc.tobytes()


def adobe_transport(fail_ocr=False):
    calls = []

    def handler(request: httpx.Request):
        calls.append((request.method, request.url.path))
        p = request.url.path
        if p == "/token":
            return httpx.Response(200, json={"access_token": "tok", "expires_in": 3600})
        if p == "/assets":
            return httpx.Response(200, json={"uploadUri": "https://upload.example/put", "assetID": "asset-1"})
        if request.url.host == "upload.example":
            return httpx.Response(200)
        if p == "/operation/ocr":
            return httpx.Response(201, headers={"location": "https://pdf-services.adobe.io/operation/ocr/job1/status"})
        if p == "/operation/ocr/job1/status":
            if fail_ocr:
                return httpx.Response(200, json={"status": "failed", "error": {"code": "BAD_PDF", "message": "corrupt", "status": 400}})
            return httpx.Response(200, json={"status": "done", "asset": {"assetID": "asset-2", "downloadUri": "https://dl.example/ocr.pdf"}})
        if request.url.host == "dl.example" and p == "/ocr.pdf":
            return httpx.Response(200, content=searchable_pdf_bytes("Account Number 1234-5678"))
        if p == "/operation/extractpdf":
            return httpx.Response(201, headers={"location": "https://pdf-services.adobe.io/operation/extractpdf/job2/status"})
        if p == "/operation/extractpdf/job2/status":
            return httpx.Response(200, json={"status": "done", "content": {"downloadUri": "https://dl.example/sd.json"}})
        if p == "/sd.json":
            return httpx.Response(200, json={"elements": [
                {"Path": "//Document/H1", "Text": "Bank Letter ", "Page": 0, "Bounds": [1, 2, 3, 4]},
                {"Path": "//Document/P", "Text": "Account Number 1234-5678", "Page": 0},
                {"Path": "//Document/Table/TR/TH[1]/P", "Text": "Date", "Page": 0},
                {"Path": "//Document/Table/TR/TH[2]/P", "Text": "Amount", "Page": 0},
                {"Path": "//Document/Table/TR[2]/TD/P", "Text": "01/02/2026", "Page": 0},
                {"Path": "//Document/Table/TR[2]/TD[2]/P", "Text": "10.00", "Page": 0}]})
        return httpx.Response(404, text="unexpected " + p)

    return httpx.MockTransport(handler), calls


def provider(transport):
    cfg = {"base_url": "https://pdf-services.adobe.io", "poll_interval_s": 0, "timeout_s": 5, "run_extract": True}
    return AdobeOCRProvider(cfg, {"en": "en-US", "hindi": "en-US"}, client=httpx.Client(transport=transport))


def test_adobe_flow_success(tmp_path, monkeypatch):
    monkeypatch.setenv("ADOBE_CLIENT_ID", "cid")
    monkeypatch.setenv("ADOBE_CLIENT_SECRET", "secret-value-123")
    transport, calls = adobe_transport()
    res = provider(transport).process_document(str(make_pdf(tmp_path)), "en", work_dir=str(tmp_path))
    assert res.ok and res.mode == "ADOBE"
    assert res.text_source == "extract_reading_order"
    assert "Account Number 1234-5678" in res.text
    assert res.tables == [[["Date", "Amount"], ["01/02/2026", "10.00"]]]
    steps = [s["step"] for s in res.api_status]
    assert steps[:4] == ["token", "asset_create", "asset_upload", "ocr_submit"]
    assert "extractpdf_poll" in steps
    saved = json.loads((tmp_path / "adobe_result.json").read_text())
    assert "secret-value-123" not in json.dumps(saved)


def test_adobe_failure_reported_as_error(tmp_path, monkeypatch):
    monkeypatch.setenv("ADOBE_CLIENT_ID", "cid")
    monkeypatch.setenv("ADOBE_CLIENT_SECRET", "s")
    transport, _ = adobe_transport(fail_ocr=True)
    res = provider(transport).process_document(str(make_pdf(tmp_path)), "en", work_dir=str(tmp_path))
    assert not res.ok and "BAD_PDF" in res.error


def test_adobe_hindi_locale_warning(tmp_path, monkeypatch):
    monkeypatch.setenv("ADOBE_CLIENT_ID", "cid")
    monkeypatch.setenv("ADOBE_CLIENT_SECRET", "s")
    transport, _ = adobe_transport()
    res = provider(transport).process_document(str(make_pdf(tmp_path)), "hindi", work_dir=str(tmp_path))
    assert res.locale_used == "en-US" and any("no locale" in w for w in res.warnings)


def test_parse_extract_reading_order():
    out = parse_extract({"elements": [{"Text": "first", "Path": "//Document/P"}, {"Text": "second", "Path": "//Document/P[2]"}]})
    assert out["text"] == "first\nsecond" and out["tables"] == []


MOCK_CFG = {"base_cer": 0.002, "scale": 0.18, "exponent": 2.0, "script_penalty": 1.6, "blank_ink_ratio": 0.002}


def test_mock_labels_and_determinism(tmp_path):
    pdf = make_pdf(tmp_path)
    transcript = {"ground_truth_text": "Account Number 1234-5678 Closing Balance $10.00", "gt_coverage": "full_page",
                  "layout_metadata": {}, "script": "Latin"}
    p = MockOCRProvider(lambda _f: transcript, MOCK_CFG)
    a, b = p.process_document(str(pdf), "en"), p.process_document(str(pdf), "en")
    assert a.mode == "MOCK_MODE" and a.provider == "mock" and a.ok
    assert any("MOCK_MODE" in w for w in a.warnings)
    assert a.text == b.text


def test_mock_unknown_document_is_error_not_invented(tmp_path):
    res = MockOCRProvider(lambda _f: None, MOCK_CFG).process_document(str(make_pdf(tmp_path)), "en")
    assert not res.ok and "no transcript" in res.error and res.text == ""


def test_mock_blank_page_returns_empty(tmp_path):
    res = MockOCRProvider(lambda _f: {"ground_truth_text": "x"}, MOCK_CFG).process_document(
        str(make_pdf(tmp_path, blank=True)), "en")
    assert res.ok and res.text == ""


def test_corrupt_text_rate():
    import numpy as np

    text = "abcdefghij " * 200
    assert corrupt_text(text, 0.0, np.random.default_rng(1)) == text
    noisy = corrupt_text(text, 0.1, np.random.default_rng(1))
    from src.evaluation.edit_distance import levenshtein
    rate = levenshtein(text, noisy) / len(text)
    assert 0.04 < rate < 0.16
