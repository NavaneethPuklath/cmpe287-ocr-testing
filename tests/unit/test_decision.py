import pytest

from src.evaluation.decision import DECISION_TABLE, DecisionInput, decide

CFG = {"pass_accuracy": 0.95, "warning_accuracy": 0.85, "review_match_confidence": 0.80}


def mk(**kw):
    base = dict(ocr_ok=True, ocr_error=None, ocr_empty=False, match_score=0.96, matched_master_id="BANK_001",
                expected_master_id="BANK_001", ocr_accuracy=0.98, important_fields_failed=[], mock_mode=False)
    base.update(kw)
    return DecisionInput(**base)


@pytest.mark.parametrize("kw,status,rule", [
    ({}, "PASS", "R8"),
    ({"ocr_accuracy": 0.95}, "PASS", "R8"),                    # boundary: >= 95% passes
    ({"ocr_accuracy": 0.9499}, "WARNING", "R7"),
    ({"ocr_accuracy": 0.85}, "WARNING", "R7"),                 # boundary: >= 85% warns
    ({"ocr_accuracy": 0.8499}, "FAIL", "R6"),
    ({"matched_master_id": "BANK_002"}, "FAIL", "R3"),
    ({"ocr_empty": True}, "FAIL", "R2"),
    ({"important_fields_failed": ["account_number"]}, "FAIL", "R5"),
    ({"match_score": 0.7999}, "REVIEW_REQUIRED", "R4"),
    ({"match_score": 0.80}, "PASS", "R8"),                     # boundary: 80% is not below 80%
    ({"ocr_ok": False, "ocr_error": "HTTP 500"}, "ERROR", "R1"),
])
def test_rules(kw, status, rule):
    d = decide(mk(**kw), CFG)
    assert (d.status, d.rule) == (status, rule)


def test_precedence_error_beats_everything():
    d = decide(mk(ocr_ok=False, ocr_empty=True, match_score=0.1, important_fields_failed=["x"]), CFG)
    assert d.status == "ERROR"


def test_empty_beats_wrong_master():
    assert decide(mk(ocr_empty=True, matched_master_id="OTHER"), CFG).rule == "R2"


def test_wrong_master_with_low_confidence_is_review_not_fail():
    d = decide(mk(matched_master_id="OTHER", match_score=0.6), CFG)
    assert d.status == "REVIEW_REQUIRED"


def test_important_field_fails_even_with_high_accuracy():
    d = decide(mk(ocr_accuracy=0.999, important_fields_failed=["closing_balance"]), CFG)
    assert d.status == "FAIL"


def test_unknown_expected_master_skips_wrong_master_rule():
    assert decide(mk(expected_master_id=None, matched_master_id="ANY"), CFG).status == "PASS"


def test_mock_mode_label():
    d = decide(mk(mock_mode=True), CFG)
    assert d.status == "PASS" and d.mode_label == "MOCK_MODE" and d.display == "PASS (MOCK_MODE)"


def test_thresholds_configurable():
    strict = {**CFG, "pass_accuracy": 0.99}
    assert decide(mk(ocr_accuracy=0.98), strict).status == "WARNING"


def test_no_ground_truth_is_review():
    d = decide(mk(ground_truth_available=False, ocr_accuracy=None), CFG)
    assert (d.status, d.rule) == ("REVIEW_REQUIRED", "R9")


def test_decision_table_documented():
    rules = [r[0] for r in DECISION_TABLE]
    assert {f"R{i}" for i in range(1, 10)} <= set(rules)
