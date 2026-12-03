"""Document matching on synthetic look-alike documents. Matching never sees file names."""
import pytest
from PIL import Image

from src.augmentation import AUGMENTATIONS, run_augmentation
from src.config import get_settings
from src.imaging.features import extract_features, hash_similarity
from src.matching.engine import MasterCandidate, classify, match_document, text_similarity
from src.synthetic.generator import bank_letter, form, handout, render


@pytest.fixture(scope="module")
def corpus():
    docs = {}
    for spec in (handout(0), handout(1), bank_letter(0), bank_letter(1), form(0)):
        _pdf, img, gt = render(spec)
        docs[spec.master_id] = (img, gt)
    masters = [MasterCandidate(mid, 1, [extract_features(img)], gt["ground_truth_text"], "full_page")
               for mid, (img, gt) in docs.items()]
    return docs, masters


def cfg():
    return get_settings().matching


@pytest.mark.parametrize("cond", ["clean", "skew", "wrinkled", "show_through", "blur"])
def test_correct_master_ranked_first(corpus, cond):
    docs, masters = corpus
    img, gt = docs["SYN_BANK_002"]
    if cond != "clean":
        img = run_augmentation(AUGMENTATIONS[cond], cond, img, "SYN_BANK_002", 99, 0.6).image
    res = match_document("SCAN_T", [extract_features(img)], 1, gt["ground_truth_text"], masters, cfg())
    assert res["best_candidate_id"] == "SYN_BANK_002"
    assert res["status"] == "MATCHED" and res["confidence_level"] == "HIGH"
    assert res["match_score"] >= 0.9


def test_lookalike_template_separated_by_distinctive_text(corpus):
    docs, masters = corpus
    _img, gt1 = docs["SYN_BANK_001"]
    sims = {m.master_id: text_similarity(gt1["ground_truth_text"], m.ground_truth_text, "full_page") for m in masters}
    assert sims["SYN_BANK_001"] > sims["SYN_BANK_002"]


def test_unregistered_document_not_matched(corpus):
    _docs, masters = corpus
    _pdf, img, gt = render(handout(2))          # same template as registered handouts, not registered
    res = match_document("SCAN_U", [extract_features(img)], 1, gt["ground_truth_text"], masters, cfg())
    assert res["status"] != "MATCHED"
    assert res["matched_master_id"] is None or res["match_score"] < 0.9


def test_visual_only_ablation_and_missing_text(corpus):
    docs, masters = corpus
    img, _gt = docs["SYN_HANDOUT_001"]
    res = match_document("SCAN_V", [extract_features(img)], 1, None, masters, cfg())
    assert res["text_signal_used"] is False
    assert res["best_candidate_id"] == "SYN_HANDOUT_001"
    assert res["candidate_documents"][0]["text_signal_missing"] is True


def test_matching_ignores_identifiers(corpus):
    """The engine only receives features + OCR text: renaming a master id changes nothing."""
    docs, masters = corpus
    img, gt = docs["SYN_HANDOUT_002"]
    renamed = [MasterCandidate(f"X{i}", m.page_count, m.features, m.ground_truth_text, m.gt_coverage)
               for i, m in enumerate(masters)]
    a = match_document("S", [extract_features(img)], 1, gt["ground_truth_text"], masters, cfg())
    b = match_document("S", [extract_features(img)], 1, gt["ground_truth_text"], renamed, cfg())
    assert a["match_score"] == b["match_score"]
    assert [c["score"] for c in a["candidate_documents"]] == [c["score"] for c in b["candidate_documents"]]


def test_page_count_signal(corpus):
    docs, masters = corpus
    img, gt = docs["SYN_FORM_001"]
    one = match_document("S", [extract_features(img)], 1, gt["ground_truth_text"], masters, cfg())
    three = match_document("S", [extract_features(img)], 3, gt["ground_truth_text"], masters, cfg())
    assert three["candidate_documents"][0]["signals"]["page_count"] == pytest.approx(1 / 3, abs=1e-3)
    assert three["match_score"] < one["match_score"]


def test_thresholds():
    c = {"matched_threshold": 0.9, "review_threshold": 0.8}
    assert classify(0.90, c) == ("MATCHED", "HIGH")
    assert classify(0.8999, c) == ("REVIEW_REQUIRED", "MEDIUM")
    assert classify(0.80, c) == ("REVIEW_REQUIRED", "MEDIUM")
    assert classify(0.7999, c) == ("UNMATCHED", "LOW")


def test_perceptual_hash_robust_to_skew(corpus):
    docs, _ = corpus
    img, _ = docs["SYN_HANDOUT_001"]
    skewed = run_augmentation(AUGMENTATIONS["skew"], "skew", img, "x", 3, 0.6).image
    a, b = extract_features(img), extract_features(skewed)
    other = extract_features(docs["SYN_BANK_001"][0])
    assert hash_similarity(a.phash, b.phash) > hash_similarity(a.phash, other.phash)
    assert abs(b.skew_deg) >= 1.5
    _ = Image
