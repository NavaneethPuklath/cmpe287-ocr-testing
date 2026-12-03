"""One-document flow, step 1: page count + thumbnails for the master-page picker."""
import importlib
import io

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from src.imaging.pdf_utils import images_to_pdf

pytestmark = pytest.mark.integration


@pytest.fixture()
def client(isolated):
    import src.api.app as app_module

    importlib.reload(app_module)
    with TestClient(app_module.app) as c:
        yield c


def test_inspect_pdf_lists_every_page(client, tmp_path):
    pages = [Image.new("RGB", (850, 1100), c) for c in ("white", "lightgray", "white")]
    pdf = images_to_pdf(pages, tmp_path / "doc.pdf", dpi=100).read_bytes()
    r = client.post("/api/doctests/inspect", files={"file": ("doc.pdf", pdf, "application/pdf")})
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["pages"] == 3 and [p["page"] for p in d["page_list"]] == [1, 2, 3]
    assert all(p["thumbnail"].startswith("data:image/jpeg;base64,") for p in d["page_list"])
    assert d["text_layer_words"] == 0


def test_inspect_image_and_rejects_other_files(client):
    buf = io.BytesIO()
    Image.new("RGB", (400, 600), "white").save(buf, "PNG")
    r = client.post("/api/doctests/inspect", files={"file": ("page.png", buf.getvalue(), "image/png")})
    assert r.status_code == 200 and r.json()["pages"] == 1
    r = client.post("/api/doctests/inspect", files={"file": ("notes.txt", b"hello", "text/plain")})
    assert r.status_code == 400
