"""Multi-page document tests through the API (real Tesseract; skipped if not installed)."""
import importlib
import io
import time

import pytest
from fastapi.testclient import TestClient

from src.augmentation import AUGMENTATIONS, run_augmentation
from src.imaging.pdf_utils import images_to_pdf
from src.ocr import tesseract
from src.synthetic.generator import bank_letter, render

pytestmark = [pytest.mark.integration, pytest.mark.skipif(not tesseract.available(), reason="Tesseract not installed")]


@pytest.fixture()
def client(isolated):
    import src.api.app as app_module

    importlib.reload(app_module)
    with TestClient(app_module.app) as c:
        yield c


def two_page_pdf(tmp_path):
    _pdf, img, gt = render(bank_letter(0))
    big = img.resize((img.width * 2, img.height * 2))
    big.info["dpi"] = (300, 300)
    skewed = run_augmentation(AUGMENTATIONS["skew"], "skew", big, "x", 3, 0.5).image
    path = images_to_pdf([big, skewed], tmp_path / "letter.pdf", dpi=300)
    return path.read_bytes(), gt


def test_document_test_run(client, tmp_path):
    data, gt = two_page_pdf(tmp_path)
    r = client.post("/api/doctests", data={"master_page": "1", "ground_truth_text": gt["ground_truth_text"]},
                    files=[("files", ("letter.pdf", data, "application/pdf"))])
    assert r.status_code == 200, r.text
    run_id = r.json()["run_ids"][0]
    t0 = time.time()
    while time.time() - t0 < 120:
        if client.get(f"/api/jobs/{r.json()['job_id']}").json()["status"] != "running":
            break
        time.sleep(0.5)
    d = client.get(f"/api/doctests/{run_id}").json()
    rep = d["report"]
    assert rep["page_count"] == 2 and len(rep["plan"]) >= 25
    assert "provided" in rep["profile"]["ground_truth_source"] or rep["profile"]["ground_truth_source"]
    for p in rep["pages"]:
        assert len(p["cases"]) == len(rep["plan"]) and p["applicable"] >= 25
        # clean master page reads (near) perfectly; the skewed copy is genuinely harder for Tesseract
        assert p["metrics"]["character_accuracy"] > (0.95 if p["role"] == "master" else 0.7)
        assert p["match"]["best_candidate_id"] == run_id
    assert rep["pages"][0]["role"] == "master" and rep["pages"][1]["role"] == "test"
    dash = client.get("/api/doctests/dashboard").json()
    assert dash["totals"]["documents"] == 1 and dash["totals"]["pages"] == 2
    assert dash["totals"]["test_cases_run"] == 2 * len(rep["plan"])
    assert client.get(f"/api/doctests/{run_id}/pages/master/image").status_code == 200
    assert client.get(f"/api/doctests/{run_id}/pages/2/image").status_code == 200
    assert client.get(f"/api/doctests/{run_id}/pages/../../x/image").status_code == 404


def test_rejects_bad_master_page(client, tmp_path):
    data, _ = two_page_pdf(tmp_path)
    r = client.post("/api/doctests", data={"master_page": "5"}, files=[("files", ("l.pdf", data, "application/pdf"))])
    assert r.status_code == 400 and "does not exist" in r.json()["error"]
    _ = io


def test_folder_upload(client, tmp_path):
    """A picked folder: two PDFs in sub-folders plus an unsupported and a damaged file."""
    data, _ = two_page_pdf(tmp_path)
    files = [("files", ("letter.pdf", data, "application/pdf")),
             ("files", ("copy.pdf", data, "application/pdf")),
             ("files", ("notes.txt", b"hello", "text/plain")),
             ("files", ("broken.pdf", b"%PDF-1.4 garbage", "application/pdf"))]
    paths = ["batch/a/letter.pdf", "batch/b/copy.pdf", "batch/notes.txt", "batch/broken.pdf"]
    r = client.post("/api/doctests", data={"master_page": "1", "paths": paths}, files=files)
    assert r.status_code == 200, r.text
    body = r.json()
    assert len(body["run_ids"]) == 2
    reasons = {s["path"]: s["reason"] for s in body["skipped"]}
    assert "unsupported" in reasons["batch/notes.txt"] and "could not be opened" in reasons["batch/broken.pdf"]
    t0 = time.time()
    while time.time() - t0 < 240 and client.get(f"/api/jobs/{body['job_id']}").json()["status"] == "running":
        time.sleep(0.5)
    runs = {r["run_id"]: r for r in client.get("/api/doctests").json()}
    assert {runs[i]["folder"] for i in body["run_ids"]} == {"batch/a", "batch/b"}
    assert all(runs[i]["status"] == "done" for i in body["run_ids"])


def test_folder_upload_with_nothing_usable(client):
    r = client.post("/api/doctests", data={"paths": ["f/a.txt"]}, files=[("files", ("a.txt", b"x", "text/plain"))])
    assert r.status_code == 400 and "no supported documents" in r.json()["error"]


def fake_adobe(page_texts, fail=False):
    """Fake PDF Services: the 'OCR' adds a text layer with the given page texts, Extract returns
    one element per line, the first line bold. No network, no transactions."""
    import httpx
    import pymupdf

    from src.ocr.adobe import AdobeOCRProvider

    state = {}

    def handler(request):
        p, host = request.url.path, request.url.host
        if p == "/token":
            return httpx.Response(200, json={"access_token": "tok", "expires_in": 3600})
        if p == "/assets":
            return httpx.Response(200, json={"uploadUri": "https://upload.example/put", "assetID": "a1"})
        if host == "upload.example":
            state["pdf"] = request.content
            return httpx.Response(200)
        if p == "/operation/ocr":
            return httpx.Response(201, headers={"location": "https://pdf-services.adobe.io/ocr/s"})
        if p == "/ocr/s":
            if fail:
                return httpx.Response(200, json={"status": "failed", "error": {"code": "QUOTA", "message": "quota exceeded", "status": 429}})
            return httpx.Response(200, json={"status": "done", "asset": {"assetID": "a2", "downloadUri": "https://dl.example/o.pdf"}})
        if host == "dl.example" and p == "/o.pdf":
            doc = pymupdf.open(stream=state["pdf"], filetype="pdf")
            for page, text in zip(doc, page_texts):
                page.insert_textbox(page.rect + (40, 40, -40, -40), text, fontsize=9)
            return httpx.Response(200, content=doc.tobytes())
        if p == "/operation/extractpdf":
            return httpx.Response(201, headers={"location": "https://pdf-services.adobe.io/ex/s"})
        if p == "/ex/s":
            return httpx.Response(200, json={"status": "done", "content": {"downloadUri": "https://dl.example/sd.json"}})
        if p == "/sd.json":
            els = []
            for i, text in enumerate(page_texts):
                for j, para in enumerate(t for t in text.split("\n") if t.strip()):
                    els.append({"Path": "//Document/P", "Text": para, "Page": i, "TextSize": 9,
                                "Font": {"name": "Arial-BoldMT" if j == 0 else "ArialMT", "weight": 700 if j == 0 else 400,
                                         "italic": False}})
            return httpx.Response(200, json={"elements": els})
        return httpx.Response(404, text="unexpected " + p)

    cfg = {"base_url": "https://pdf-services.adobe.io", "poll_interval_s": 0, "timeout_s": 5, "run_extract": True}
    return AdobeOCRProvider(cfg, {"english": "en-US"}, client=httpx.Client(transport=httpx.MockTransport(handler)))


def _wait(client, job_id, limit=240):
    t0 = time.time()
    while time.time() - t0 < limit and client.get(f"/api/jobs/{job_id}").json()["status"] == "running":
        time.sleep(0.5)


def test_engine_both_compares_tesseract_and_adobe(client, tmp_path, monkeypatch):
    from src.doctest import runner

    data, gt = two_page_pdf(tmp_path)
    monkeypatch.setattr(runner, "ADOBE_PROVIDER", fake_adobe([gt["ground_truth_text"]] * 2))
    r = client.post("/api/doctests", data={"engine": "both", "ground_truth_text": gt["ground_truth_text"]},
                    files=[("files", ("letter.pdf", data, "application/pdf"))])
    assert r.status_code == 200, r.text
    ids = r.json()["run_ids"]
    assert len(ids) == 2
    _wait(client, r.json()["job_id"])
    reps = {client.get(f"/api/doctests/{i}").json()["report"]["ocr_engine"]: client.get(f"/api/doctests/{i}").json()["report"]
            for i in ids}
    assert set(reps) == {"tesseract", "adobe"}
    ad = reps["adobe"]
    assert ad["adobe"]["text_source"] == "extract_reading_order"
    for p in ad["pages"]:
        # the fake Adobe returns the exact text, so accuracy is ~perfect on both pages
        assert p["metrics"]["character_accuracy"] > 0.97
        status = {c["id"]: c for c in p["cases"]}
        assert status["OCR-04"]["status"] == "N/A"                    # Adobe gives no confidence
        assert status["MAT-01"]["status"] == "PASS"                   # same file under two engines is one document
        assert p["context"]["layout"]["words"] > 20                    # word boxes from the OCR text layer
    dash = client.get("/api/doctests/dashboard").json()
    assert set(dash["engines"]) == {"tesseract", "adobe"}
    cmp = dash["engine_comparison"]
    assert len(cmp) == 1 and len(cmp[0]["pages"]) == 2 and cmp[0]["avg_char"]["adobe"] > 0.97
    assert cmp[0]["engines"] == ["tesseract", "adobe"]


def test_adobe_failure_marks_only_adobe_run(client, tmp_path, monkeypatch):
    from src.doctest import runner

    data, gt = two_page_pdf(tmp_path)
    monkeypatch.setattr(runner, "ADOBE_PROVIDER", fake_adobe([""], fail=True))
    r = client.post("/api/doctests", data={"engine": "both"}, files=[("files", ("letter.pdf", data, "application/pdf"))])
    _wait(client, r.json()["job_id"])
    runs = {x["ocr_engine"]: x for x in client.get("/api/doctests").json()}
    assert runs["tesseract"]["status"] == "done"
    assert runs["adobe"]["status"] == "failed" and "quota exceeded" in runs["adobe"]["message"]
    assert "tok" not in runs["adobe"]["message"]


def test_adobe_requires_credentials(client, tmp_path):
    data, _ = two_page_pdf(tmp_path)
    r = client.post("/api/doctests", data={"engine": "adobe"}, files=[("files", ("l.pdf", data, "application/pdf"))])
    assert r.status_code == 400 and "not configured" in r.json()["error"]
    assert client.get("/api/doctests/engines").json()["adobe"]["configured"] is False



def with_text_layer(pdf_bytes, texts, rotate_last=False):
    """Simulate a scanner app with text recognition on: invisible text (render mode 3) over the images."""
    import pymupdf

    doc = pymupdf.open(stream=pdf_bytes, filetype="pdf")
    for page, text in zip(doc, texts):
        page.insert_textbox(page.rect + (40, 40, -40, -40), text, fontsize=9, render_mode=3)
    doc.set_metadata({"producer": "Adobe Scan for iOS (test)"})
    return doc.tobytes()


def test_scanner_text_layer_engine(client, tmp_path):
    data, gt = two_page_pdf(tmp_path)
    scanned = with_text_layer(data, [gt["ground_truth_text"]] * 2)
    r = client.post("/api/doctests", data={"engine": "scan_text,tesseract", "ground_truth_text": gt["ground_truth_text"]},
                    files=[("files", ("scan.pdf", scanned, "application/pdf"))])
    assert r.status_code == 200, r.text
    assert len(r.json()["run_ids"]) == 2 and r.json()["notes"] == []
    _wait(client, r.json()["job_id"])
    reps = [client.get(f"/api/doctests/{i}").json()["report"] for i in r.json()["run_ids"]]
    st = {x["ocr_engine"]: x for x in reps}["scan_text"]
    assert st["text_layer"]["producer"] == "Adobe Scan for iOS (test)" and st["text_layer"]["words"] > 40
    for p in st["pages"]:
        assert p["metrics"]["character_accuracy"] > 0.97
        cases = {c["id"]: c["status"] for c in p["cases"]}
        assert cases["OCR-04"] == "N/A" and cases["MAT-01"] == "PASS"
        assert p["context"]["layout"]["words"] > 40
    cmp = client.get("/api/doctests/dashboard").json()["engine_comparison"]
    assert cmp[0]["engines"] == ["scan_text", "tesseract"]


def test_scan_text_without_text_layer(client, tmp_path):
    data, _ = two_page_pdf(tmp_path)          # images only, like a scan with text recognition off
    r = client.post("/api/doctests", data={"engine": "scan_text"}, files=[("files", ("s.pdf", data, "application/pdf"))])
    assert r.status_code == 400 and "no embedded text layer" in r.json()["error"]
    r = client.post("/api/doctests", data={"engine": "scan_text,tesseract"},
                    files=[("files", ("s.pdf", data, "application/pdf"))])
    assert r.status_code == 200 and len(r.json()["run_ids"]) == 1
    assert "no embedded text layer" in r.json()["notes"][0]["reason"]
    _wait(client, r.json()["job_id"])


def test_two_scans_of_same_document_count_as_one(client, tmp_path):
    """Two different files with the same verified ground truth, in one batch, are one document for
    matching: a page matched to either file's master passes MAT-01."""
    from src.doctest import runner

    data, gt = two_page_pdf(tmp_path)
    other = with_text_layer(data, ["x"])                  # different bytes (new hash), identical pages
    profile = {"document_name": "Letter", "ground_truth_text": gt["ground_truth_text"]}
    ids = runner.create_runs([("a.pdf", data)], ground_truth=profile) + \
        runner.create_runs([("b.pdf", other)], ground_truth=profile)
    runner.process_runs(ids)
    assert runner.document_identity(runner.get_run(ids[0])) == runner.document_identity(runner.get_run(ids[1]))
    for rid in ids:
        for p in runner.get_report(rid)["pages"]:
            assert {c["id"]: c["status"] for c in p["cases"]}["MAT-01"] == "PASS"
            assert p["decision"]["rule"] != "R3"
