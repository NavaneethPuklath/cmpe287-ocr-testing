"""Per-page document test engine: entity extraction, text preparation, orientation,
and the full case catalog on a synthetic page with real Tesseract OCR."""
import pytest

from src.doctest.analysis import dehyphenate, layout_stats, vocab_of
from src.doctest.cases import CATALOG, build_profile, evaluate_page, grade
from src.doctest.cases import test_plan as make_plan
from src.doctest.entities import detect_language, extract
from src.ocr import tesseract

needs_tesseract = pytest.mark.skipif(not tesseract.available(), reason="Tesseract not installed")


def test_entities():
    text = ("Released July 2026 (v3.1.0). ORCID 0009-0003-2599-6158. See hbr.org/executive-subscription or "
            "mail info@example.org. Meeting at 10:30 AM for 100 ms. Data 1985–2017: 20,030 letters, 0.155 [1].")
    e = extract(text)
    assert "July 2026" in e["dates"] and "1985–2017" in e["dates"]
    assert "v3.1.0" in e["identifiers"] and "0009-0003-2599-6158" in e["identifiers"]
    assert e["urls"] == ["hbr.org/executive-subscription"] and e["emails"] == ["info@example.org"]
    assert "10:30 AM" in e["times"] and "100 ms" in e["times"]
    assert "20,030" in e["numbers"] and "0.155" in e["numbers"] and "030" not in e["numbers"]
    assert e["citations"] == ["[1]"] and "–" in e["symbols"]


def test_language_detection():
    assert detect_language("This is the text of a page and it is in English.")["language"] == "english"
    assert detect_language("सभी खाताधारकों को सूचित किया जाता है")["script"] == "Devanagari"


def test_dehyphenation_respects_real_compounds():
    vocab = vocab_of("extraction under matching-parity rules")
    out, joined = dehyphenate("Extrac-\ntion under matching-\nparity rules", vocab)
    assert out == "Extraction under matching-parity rules" and joined == ["Extraction"]


def test_grade():
    assert grade(0.96, 0.95, 0.85) == "PASS" and grade(0.9, 0.95, 0.85) == "WARNING" and grade(0.5, 0.95, 0.85) == "FAIL"
    assert grade(1.5, 2.0, 3.5, higher_is_better=False) == "PASS" and grade(None, 1, 0) == "N/A"


def test_catalog_has_at_least_25_cases_and_unique_ids():
    ids = [c[0] for c in CATALOG]
    assert len(ids) >= 25 and len(set(ids)) == len(ids)


@pytest.fixture(scope="module")
def synthetic_page():
    from src.synthetic.generator import render, magazine

    pdf, img, gt = render(magazine(0))
    img.info["dpi"] = (150, 150)
    big = img.resize((img.width * 2, img.height * 2))     # ~300 DPI like the real scans
    big.info["dpi"] = (300, 300)
    return big, gt


@needs_tesseract
def test_full_catalog_on_synthetic_two_column_page(synthetic_page):
    from src.doctest.analysis import analyse_page
    from src.config import get_settings

    img, gt = synthetic_page
    A = analyse_page(img)
    P = build_profile({"ground_truth_text": gt["ground_truth_text"], "document_name": "mag", "columns": 2}, A)
    plan = make_plan(P)
    assert len(plan) == len(CATALOG) and sum(p["applicable"] for p in plan) >= 25
    match = {"best_candidate_id": "RUN", "match_score": 1.0, "status": "MATCHED"}
    ev = evaluate_page(P, A, match, "RUN", 1000, get_settings().decision["important_field_patterns"])
    assert len(ev["cases"]) == len(CATALOG) and ev["applicable"] >= 25
    assert ev["metrics"]["character_accuracy"] > 0.95           # clean born-digital page
    status = {c["id"]: c["status"] for c in ev["cases"]}
    assert status["IMG-01"] == "PASS" and status["MAT-01"] == "PASS" and status["OCR-01"] == "PASS"
    assert status["LAY-02"] == "PASS"                            # two columns detected
    assert status["ENT-04"] == "N/A"                             # no email on the page


@needs_tesseract
def test_orientation_upside_down_and_sideways(synthetic_page):
    from src.doctest.analysis import orient_and_ocr

    img, _gt = synthetic_page
    for applied, expected in ((180, 180), (90, 90), (270, 270)):   # engine returns clockwise fix
        rotated = img.rotate(applied, expand=True, fillcolor=(255, 255, 255))   # PIL: counter-clockwise
        o = orient_and_ocr(rotated)
        assert o["rotation"] == expected, o["orientation_scores"]


def test_layout_stats_columns():
    from src.ocr.tesseract import Word

    words = []
    for line in range(12):
        for col, x in enumerate((50, 520)):
            for k in range(4):
                words.append(Word("word", 90, x + k * 90, 100 + line * 30, 80, 20, col + 1, 1, line + 1, k + 1))
    assert layout_stats(words, 1000)["columns"] == 2


def test_adobe_extract_styles_and_style_aware_check():
    from src.doctest.adobe_engine import parse_extract_pages
    from src.doctest.cases import styled

    data = {"elements": [
        {"Text": "Bold Title", "Page": 0, "Font": {"name": "Helvetica-Bold", "weight": 700}},
        {"Text": "Body with", "Page": 0, "Font": {"name": "Helvetica", "weight": 400},
         "Kids": [{"Text": "an italic phrase", "Page": 0, "Font": {"name": "Helvetica-Oblique", "italic": True}}]},
        {"Text": "print(x)", "Page": 1, "Font": {"name": "CourierNewPSMT", "monospaced": True}},
        {"Text": "ignored", "Page": 7}]}
    texts, spans = parse_extract_pages(data, 2)
    assert texts[0].startswith("Bold Title") and texts[1] == "print(x)"
    assert [s["bold"] for s in spans[0]] == [True, False, False]
    assert spans[0][2]["italic"] and spans[1][0]["monospaced"]
    got = []
    styled("TYP-04", ["Bold Title", "Body with"], spans[0], "bold", lambda x: True,
           lambda cid, status, actual, metric, detail: got.append((status, actual)))
    assert got[0][0] == "WARNING" and "read but not bold: Body with" in got[0][1]



def test_text_layer_box_rotation():
    from src.doctest.text_layer import rotate_box

    size = (100, 200)                         # W x H before rotation
    assert rotate_box(10, 20, 30, 5, size, 0) == (10, 20, 30, 5)
    assert rotate_box(10, 20, 30, 5, size, 180) == (60, 175, 30, 5)
    assert rotate_box(10, 20, 30, 5, size, 90) == (175, 10, 5, 30)    # clockwise: x' = H - (y + h), y' = x
    assert rotate_box(10, 20, 30, 5, size, 270) == (20, 60, 5, 30)    # counter-clockwise: x' = y, y' = W - (x + w)


def test_text_layer_rotation_matches_pil():
    """A dark box drawn on an image lands where rotate_box says after PIL's upright rotation."""
    import numpy as np
    from PIL import Image, ImageDraw

    from src.doctest.text_layer import rotate_box
    from src.ocr.tesseract import rotate_upright

    img = Image.new("RGB", (100, 200), "white")
    ImageDraw.Draw(img).rectangle([10, 20, 39, 24], fill="black")
    for rot in (90, 180, 270):
        out = np.asarray(rotate_upright(img, rot).convert("L")) < 128
        ys, xs = np.where(out)
        x, y, w, h = rotate_box(10, 20, 30, 5, img.size, rot)
        assert (xs.min(), ys.min(), xs.max() - xs.min() + 1, ys.max() - ys.min() + 1) == (x, y, w, h), rot
