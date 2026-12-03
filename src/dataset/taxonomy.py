"""Document-type and condition vocabularies shared by the dataset tools, the test
generator and the coverage report."""
from __future__ import annotations

DOCUMENT_TYPES = {
    "handout": "Handout",
    "bank_statement": "Bank letter / bank statement",
    "two_column_magazine": "Two-column magazine",
    "form": "Structured form",
    "hindi_english": "Hindi/English bilingual document",
}

# Required scanning conditions (spec) -> display label.
CONDITIONS = {
    "clean": "Clean",
    "wrinkled": "Wrinkled page",
    "show_through": "Back-page show-through",
    "spine_skew": "Book-spine skew",
    "faded_print": "Faded print",
    "blur": "Blur",
    "rotation": "Rotation",
    "photocopy": "Photocopy",
    "low_light": "Low light",
    "fax": "Fax-like degradation",
}
# Conditions that exist in addition to the required ten.
EXTRA_CONDITIONS = {"skew": "Skew (2-5 deg, dataset)"}

DATASET_CONDITIONS = ("clean", "blur", "skew", "photocopy", "low_light", "fax")
REQUIRED_LANGUAGES = ("english", "hindi")

LANGUAGE_CODES = {"english": "en", "hindi": "hi", "marathi": "mr", "bengali": "bn"}
CODE_TO_LANGUAGE = {v: k for k, v in LANGUAGE_CODES.items()}


def normalize_language(lang: str | None) -> str:
    lang = (lang or "english").strip().lower()
    return CODE_TO_LANGUAGE.get(lang, lang)


def dataset_document_type(family: str, pack: str, language: str) -> str:
    """Map a dataset family onto one of the five project document categories."""
    language = normalize_language(language)
    fam = (family or "").lower()
    if language == "hindi":
        return "hindi_english"
    if pack == "banking" and ("statement" in fam or "bank" in fam or "account" in fam):
        return "bank_statement"
    if "bank_statement" in fam or "account_statement" in fam:
        return "bank_statement"
    return "form"
