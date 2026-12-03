import pytest

from src.evaluation.edit_distance import align, find_best_window, levenshtein, semiglobal
from src.evaluation.metrics import compute_metrics


@pytest.mark.parametrize("a,b,d", [("", "", 0), ("abc", "", 3), ("", "abc", 3), ("kitten", "sitting", 3),
                                   ("flaw", "lawn", 2), ("same", "same", 0), ("नमस्ते", "नमस्त", 1)])
def test_levenshtein(a, b, d):
    assert levenshtein(a, b) == d


def test_levenshtein_matches_reference_implementation():
    import random

    def ref(a, b):
        prev = list(range(len(b) + 1))
        for i, ca in enumerate(a, 1):
            cur = [i]
            for j, cb in enumerate(b, 1):
                cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
            prev = cur
        return prev[-1]

    rng = random.Random(0)
    for _ in range(200):
        a = "".join(rng.choice("abc ") for _ in range(rng.randint(0, 15)))
        b = "".join(rng.choice("abc ") for _ in range(rng.randint(0, 15)))
        assert levenshtein(a, b) == ref(a, b)


def test_word_alignment_counts():
    a = align("the quick brown fox".split(), "the quack brown fox jumps".split())
    assert (a.substitutions, a.deletions, a.insertions, a.hits) == (1, 0, 1, 3)
    b = align("a b c d".split(), "a c d".split())
    assert (b.substitutions, b.deletions, b.insertions) == (0, 1, 0)


def test_semiglobal_and_window():
    d, end = semiglobal("balance", "your closing balance is")
    assert d == 0 and end == len("your closing balance")
    d, s, e = find_best_window("acount", "the account number")
    assert d == 1 and "the account number"[s:e] in ("account", "count")   # both are distance 1


def full_master(text):
    return {"ground_truth_text": text, "gt_coverage": "full_page", "expected_fields": [], "layout_metadata": {}}


def test_cer_wer_full_page():
    m = compute_metrics("the quick brown fox", full_master("The quick brown fox."), [])
    assert m.character_error_rate == 0 and m.word_error_rate == 0 and m.character_accuracy == 1.0
    m = compute_metrics("the quack brown", full_master("the quick brown fox"), [])
    # chars: "the quick brown fox"(19) vs "the quack brown"(15): 1 sub + 4 del = 5
    assert m.character_error_rate == round(5 / 19, 4)
    assert m.word_error_rate == round(2 / 4, 4)
    assert (m.missing_words, m.incorrect_words, m.extra_words) == (1, 1, 0)


def test_cer_can_exceed_one_but_accuracy_clamped():
    m = compute_metrics("completely different and much longer text here", full_master("abc"), [])
    assert m.character_error_rate > 1
    assert m.character_accuracy == 0.0


def test_empty_ocr_flagged():
    m = compute_metrics("", full_master("some text"), [])
    assert m.ocr_empty and m.character_accuracy == 0.0 and m.reading_order_accuracy is None


def test_fields_only_mode_ignores_extra_label_text():
    master = {"ground_truth_text": "JORDAN ELLIS\n0005829012417", "gt_coverage": "fields_only",
              "expected_fields": [{"key": "borrower_name", "value": "JORDAN ELLIS"},
                                  {"key": "account_number", "value": "0005829012417"}], "layout_metadata": {}}
    ocr = "CHECKING STATEMENT Customer: JORDAN ELLIS Account Number 0005829012417 Page 1 of 2"
    m = compute_metrics(ocr, master, ["account"])
    assert m.character_error_rate == 0 and m.word_error_rate == 0 and m.field_accuracy == 1.0
    assert m.extra_words == 0


def test_reading_order_two_columns():
    master = {"ground_truth_text": "", "gt_coverage": "full_page", "expected_fields": [],
              "layout_metadata": {"blocks": [{"text": "alpha column one text", "reading_order": 0},
                                             {"text": "bravo column one more", "reading_order": 1},
                                             {"text": "charlie column two text", "reading_order": 2}]}}
    master["ground_truth_text"] = "alpha column one text bravo column one more charlie column two text"
    good = compute_metrics(master["ground_truth_text"], master, [])
    bad = compute_metrics("charlie column two text alpha column one text bravo column one more", master, [])
    assert good.reading_order_accuracy == 1.0
    assert bad.reading_order_accuracy < 1.0


def test_table_accuracy_extracted_and_fallback():
    master = full_master("Date Amount 01/02/2026 10.00")
    master["layout_metadata"] = {"tables": [{"rows": [["Date", "Amount"], ["01/02/2026", "10.00"]]}]}
    m = compute_metrics("Date Amount 01/02/2026 10.00", master, [], extracted_tables=[[["Date", "Amount"], ["01/02/2026", "1O.00"]]])
    assert m.table_accuracy == 0.75 and m.table_method == "extracted_table_cells"
    m2 = compute_metrics("Date Amount 01/02/2026 10.00", master, [])
    assert m2.table_accuracy == 1.0 and m2.table_method == "ocr_text_search"
