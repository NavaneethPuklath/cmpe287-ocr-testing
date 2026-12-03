"""Upload & Compare workflow: role selection, compare-all, full report (mock mode, isolated)."""
import importlib
import io
import time

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from src.augmentation import AUGMENTATIONS, run_augmentation
from src.synthetic.generator import bank_letter, handout, render
from tests.conftest import png_bytes

pytestmark = pytest.mark.integration


@pytest.fixture()
def client(isolated):
    import src.api.app as app_module

    importlib.reload(app_module)
    with TestClient(app_module.app) as c:
        yield c


def wait_job(client, job_id, timeout=60):
    t0 = time.time()
    while time.time() - t0 < timeout:
        j = client.get(f"/api/jobs/{job_id}").json()
        if j["status"] != "running":
            return j
        time.sleep(0.2)
    raise AssertionError("job did not finish")


def degraded_png(img, cond="skew", seed=5):
    return png_bytes(run_augmentation(AUGMENTATIONS[cond], cond, img, "x", seed, 0.6).image)


def upload(client, role, files, **form):
    return client.post("/api/workspace/upload", data={"role": role, **form},
                       files=[("files", f) for f in files])


def test_role_is_required_and_validated(client):
    r = upload(client, "boss", [("a.png", png_bytes(Image.new("RGB", (50, 50), "white")), "image/png")])
    assert r.status_code == 400 and "role" in r.json()["error"]


def test_master_pdf_text_layer_becomes_ground_truth_and_compare_all(client):
    pdf_bank, img_bank, gt_bank = render(bank_letter(0))
    pdf_hand, img_hand, _gt = render(handout(0))
    r = upload(client, "master", [("bank_letter.pdf", pdf_bank, "application/pdf"),
                                  ("handout.pdf", pdf_hand, "application/pdf")], document_type="bank_statement")
    assert r.status_code == 200, r.text
    created = r.json()["created"]
    assert len(created) == 2 and all(c["gt_source"] == "pdf_text_layer" for c in created)
    bank_id = created[0]["master_id"]

    r = upload(client, "test", [("phone_photo.png", degraded_png(img_bank, "skew"), "image/png"),
                                ("wrinkled_copy.png", degraded_png(img_hand, "wrinkled"), "image/png")])
    assert r.status_code == 200 and len(r.json()["created"]) == 2
    ws = client.get("/api/workspace").json()
    assert len(ws["masters"]) == 2 and len(ws["tests"]) == 2 and not any(t["compared"] for t in ws["tests"])

    job = client.post("/api/workspace/compare", data={"scope": "workspace"}).json()
    assert job["pending"] == 2
    assert wait_job(client, job["job_id"])["status"] == "done"
    ws = client.get("/api/workspace").json()
    by_name = {t["filename"]: t["result"] for t in ws["tests"]}
    bank_res = by_name["phone_photo.png"]
    assert bank_res["matched_master_id"] == bank_id and bank_res["match_status"] == "MATCHED"
    assert bank_res["masters_compared"] == 2
    assert bank_res["mock_transcript_source"] == "visual_match"
    assert bank_res["character_accuracy"] is not None and bank_res["status"] in ("PASS", "WARNING", "FAIL")

    d = client.get(f"/api/results/{bank_res['result_id']}/details").json()
    assert set(d) >= {"verdict", "accuracy", "input_model", "matching_context", "fields", "comparison", "timings"}
    im = d["input_model"]
    assert im["test_document"]["filename"] == "phone_photo.png" and im["test_document"]["converted_to_pdf"]
    assert im["reference_master"]["gt_source"] == "pdf_text_layer"
    assert im["ocr"]["mode"] == "MOCK_MODE" and im["ocr"]["mock_transcript_source"] == "visual_match"
    assert im["configuration"]["matching_weights"]["w_text"] == 0.4
    assert "degradation" in im["image_quality"]
    mc = d["matching_context"]
    assert mc["text_signal_used"] is False          # simulated text never used for matching
    assert len(mc["candidates"]) == 2 and mc["candidates"][0]["master_id"] == bank_id
    assert d["comparison"]["diff"] and d["comparison"]["ground_truth_text"]

    # nothing pending now; re-compare runs them again
    assert client.post("/api/workspace/compare", data={"scope": "workspace"}).status_code == 400
    job = client.post("/api/workspace/compare", data={"scope": "workspace", "recompare": "true"}).json()
    assert job["pending"] == 2 and wait_job(client, job["job_id"])["status"] == "done"


def test_master_without_ground_truth_gives_review_not_fake_accuracy(client):
    _pdf, img, _gt = render(bank_letter(1))
    r = upload(client, "master", [("scan_of_original.png", png_bytes(img), "image/png")], document_type="bank_statement")
    created = r.json()["created"][0]
    assert created["gt_source"] == "none" and created["warnings"]
    upload(client, "test", [("copy.png", degraded_png(img, "skew"), "image/png")])
    job = client.post("/api/workspace/compare", data={"scope": "workspace"}).json()
    wait_job(client, job["job_id"])
    res = client.get("/api/workspace").json()["tests"][0]["result"]
    assert res["matched_master_id"] == created["master_id"]
    assert res["character_accuracy"] is None
    assert res["status"] in ("REVIEW_REQUIRED", "ERROR")
    d = client.get(f"/api/results/{res['result_id']}/details").json()
    assert d["accuracy"]["not_computed_reason"]


def test_ground_truth_with_multiple_masters_rejected(client):
    _p, img, _g = render(handout(1))
    files = [("a.png", png_bytes(img), "image/png"), ("b.png", png_bytes(img), "image/png")]
    r = upload(client, "master", files, ground_truth_text="some text", document_type="handout")
    assert r.status_code == 400


def test_bad_files_reported_per_file_and_remove(client):
    _p, img, _g = render(handout(1))
    r = upload(client, "test", [("ok.png", png_bytes(img), "image/png"), ("bad.exe", b"MZ", "application/x")])
    body = r.json()
    assert len(body["created"]) == 1 and body["errors"][0]["filename"] == "bad.exe"
    item = body["created"][0]["item_id"]
    assert client.delete(f"/api/workspace/{item}").status_code == 200
    assert client.get("/api/workspace").json()["tests"] == []
    assert client.delete("/api/workspace/WS_NOPE").status_code == 404
    _ = io
