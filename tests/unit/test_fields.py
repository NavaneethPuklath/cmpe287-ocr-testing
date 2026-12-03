from src.evaluation.metrics import canonical_value, compare_field, compute_metrics, is_important
from src.evaluation.normalize import normalize_text

PATTERNS = ["account", "date", "amount", "balance", "total"]


def cf(key, expected, ocr, comb=False):
    n = normalize_text(ocr)
    return compare_field(key, expected, n, n.replace(" ", ""), comb, PATTERNS)


def test_exact_field_found():
    r = cf("account_number", "4956-4272-7440", "Account Number: 4956-4272-7440")
    assert r.exact_match and r.cer == 0 and r.important and r.match_rule == "exact"


def test_one_digit_wrong_is_failure():
    r = cf("closing_balance", "$4,800.95", "Closing Balance: $4,860.95")
    assert not r.exact_match and r.important and r.cer > 0


def test_ocr_letter_for_digit_is_failure():
    assert not cf("amount_due", "$161.21", "Minimum Amount Due: $l61.21").exact_match
    assert not cf("expiry_date", "08/14/2032", "EXP 08/14/l2032").exact_match


def test_value_equivalent_currency_symbol():
    r = cf("closing_balance", "$4,800.95", "Closing Balance: 4800.95")
    assert r.exact_match and r.match_rule == "value_equivalent"
    assert canonical_value("₹ 11,730.00") == canonical_value("11730.00")


def test_comb_field_whitespace_insensitive():
    r = cf("ssn", "123456789", "SSN 1 2 3 4 5 6 7 8 9", comb=True)
    assert r.exact_match


def test_missing_field_not_located():
    r = cf("account_number", "0005829012417", "nothing relevant here")
    assert not r.located and not r.exact_match


def test_important_detection():
    assert is_important("statement_date", PATTERNS)
    assert is_important("Account_Number", PATTERNS)
    assert not is_important("customer_name", PATTERNS)


def test_important_field_failures_listed_even_if_text_good():
    master = {"ground_truth_text": "Account 1234-5678 Name Avery Castillo Note thank you for banking with us today",
              "gt_coverage": "full_page", "layout_metadata": {},
              "expected_fields": [{"key": "account_number", "value": "1234-5678"},
                                  {"key": "customer_name", "value": "Avery Castillo"}]}
    m = compute_metrics("Account 1234-5679 Name Avery Castillo Note thank you for banking with us today", master,
                        PATTERNS)
    assert m.character_accuracy > 0.98
    assert m.important_fields_failed == ["account_number"]
    assert m.field_accuracy == 0.5


def test_value_elsewhere_on_page_does_not_hide_a_tampered_field():
    """Regression: the closing balance also appears in the transaction table. A tampered printed
    balance must still fail, even though the master's number occurs elsewhere on the page."""
    gt = "Date Amount Balance\n02/20/2026 -532.48 4,800.95\nClosing Balance: $4,800.95\nMinimum Amount Due: $161.21"
    master = {"ground_truth_text": gt, "gt_coverage": "full_page", "layout_metadata": {},
              "expected_fields": [{"key": "closing_balance", "value": "$4,800.95"},
                                  {"key": "amount_due", "value": "$161.21"}]}
    tampered = gt.replace("Closing Balance: $4,800.95", "Closing Balance: $5700.00")
    m = compute_metrics(tampered, master, PATTERNS)
    assert m.important_fields_failed == ["closing_balance"]
    bal = next(f for f in m.fields if f.key == "closing_balance")
    assert bal.found == "$5700.00"
    ok = compute_metrics(gt.replace("$4,800.95", "4800.95"), master, PATTERNS)   # only '$' and ',' differ
    assert ok.important_fields_failed == []


def test_glued_label_is_not_a_value_error():
    master = {"ground_truth_text": "Reference No.: REF/2026/1 Date: 06/02/2026 Amount: ₹ 500.00", "gt_coverage": "full_page",
              "layout_metadata": {}, "expected_fields": [{"key": "notice_date", "value": "06/02/2026"}]}
    m = compute_metrics("Reference No.: REF/2026/1 Date:06/02/2026 Amount: ₹ 500.00", master, PATTERNS)
    assert m.important_fields_failed == []
