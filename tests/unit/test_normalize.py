from src.evaluation.normalize import compact, normalize_text, strip_token, tokenize


def test_lowercase_and_whitespace():
    assert normalize_text("  Hello\tWORLD \r\n  again ") == "hello world again"


def test_line_breaks_can_be_kept():
    assert normalize_text("A\r\nB\rC", keep_newlines=True) == "a\nb\nc"


def test_edge_punctuation_removed_inner_kept():
    assert normalize_text('"Hello," she said.') == "hello she said"
    assert normalize_text("APT-3B, (12/31/2025)") == "apt-3b 12/31/2025"


def test_numbers_and_currency_preserved():
    assert normalize_text("Balance: $1,234.56.") == "balance $1,234.56"
    assert normalize_text("राशि / Amount: ₹ 11,730.00") == "राशि amount ₹ 11,730.00"
    assert strip_token("50%.") == "50%"


def test_typographic_characters_mapped():
    assert normalize_text("It’s “quoted” – ok") == "it's quoted ok"


def test_devanagari_preserved_and_nfc():
    text = "सुकन्या समृद्धि खाता योजना।"
    out = normalize_text(text)
    assert out == "सुकन्या समृद्धि खाता योजना"
    decomposed = "क़"   # KA + NUKTA -> NFC keeps a single canonical form
    assert normalize_text(decomposed) == normalize_text("क़")


def test_tokenize_and_compact():
    assert tokenize("One, two  THREE") == ["one", "two", "three"]
    assert compact("A B  C") == "abc"


def test_empty():
    assert normalize_text(None) == ""
    assert normalize_text("   ") == ""
