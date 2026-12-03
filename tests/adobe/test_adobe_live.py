"""Live Adobe PDF Services tests. They CONSUME TRANSACTIONS and are skipped unless
RUN_ADOBE_TESTS=1 and credentials are set. Run with:

    RUN_ADOBE_TESTS=1 pytest -m adobe tests/adobe
"""
import os

import pytest

from src.config import adobe_credentials_present, get_settings
from src.imaging.pdf_utils import images_to_pdf
from src.ocr.adobe import AdobeOCRProvider
from src.synthetic.generator import bank_letter, render

pytestmark = [
    pytest.mark.adobe,
    pytest.mark.skipif(os.environ.get("RUN_ADOBE_TESTS") != "1" or not adobe_credentials_present(),
                       reason="set RUN_ADOBE_TESTS=1 and ADOBE_CLIENT_ID/ADOBE_CLIENT_SECRET to run"),
]


def test_live_ocr_and_extract(tmp_path):
    s = get_settings()
    _pdf, img, gt = render(bank_letter(0))
    pdf = images_to_pdf([img], tmp_path / "scan.pdf")
    res = AdobeOCRProvider(s.adobe, s.ocr["adobe_locale"]).process_document(str(pdf), "en", work_dir=str(tmp_path))
    assert res.ok, res.error
    assert "Cedar Valley" in res.text
    assert (tmp_path / "adobe_ocr.pdf").exists()
    assert all(step["ok"] for step in res.api_status)
