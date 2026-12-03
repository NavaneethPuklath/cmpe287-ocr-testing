# Test plan

Aligned with the CMPE 287 topics: (1) AI test modeling & decision tables, (2) test-case
generation & data augmentation, (3) test-scripting approaches, (4) test validation, (5) test coverage.

## 1. Test model

**System under test:** scanned document → Adobe OCR (+ our matcher) → recognised text and fields.

**Input space (test factors)**

| Factor | Values |
|---|---|
| Document type | handout, bank_statement, two_column_magazine, form, hindi_english |
| Scan condition | clean, wrinkled, show_through, spine_skew, faded_print, blur, rotation, photocopy, low_light, fax (+ skew) |
| Language / script | English (Latin), Hindi (Devanagari) required; Marathi, Bengali extra |
| Upload format | PNG, JPEG, TIFF, PDF (assigned by condition: fax→TIFF, low light→JPEG, photocopy→PDF) |
| Registry state | master registered / not registered (hold-out) |
| Content integrity | printed copy equals master / field tampered |

**Outputs observed:** match status + score, OCR text, CER/WER, field results, reading
order, decision status, timings.

### Decision table

| # | Condition | Result |
|---|---|---|
| R1 | OCR provider / Adobe API failed | ERROR |
| R2 | OCR result is empty | FAIL |
| R3 | Wrong master matched (score ≥ 80 %) | FAIL |
| R4 | Match confidence < 80 % | REVIEW_REQUIRED |
| R9 | Matched master has no ground truth (accuracy cannot be measured) | REVIEW_REQUIRED |
| R5 | Important field (account, date, amount, balance…) incorrect | FAIL |
| R6 | OCR accuracy < 85 % | FAIL |
| R7 | 85 % ≤ OCR accuracy < 95 % | WARNING |
| R8 | Correct master and OCR accuracy ≥ 95 % | PASS |
| — | Mock OCR used | label MOCK_MODE (status unchanged) |

R9 was added for the Upload & Compare workflow, where users may register masters without ground
truth. Without it, OCR would be scored against empty text and reported as a misleading FAIL.
Rules are evaluated top-down (first match wins). Each boundary (0.95, 0.85, 0.80) is
unit-tested on both sides, and so is every precedence pair (`tests/unit/test_decision.py`).

## 2. Test-case generation and augmentation

`src/testing/generator.py` turns every manifest row into a test case (`TC__<master>__<condition>`):

| Category | Source | Oracle (expected_result) |
|---|---|---|
| positive | scan of a registered master | `PASS|WARNING` (requirement: correct master, OCR ≥ 85 %, no important-field error) |
| negative_unregistered | `data/holdout/*` | `REVIEW_REQUIRED` (must not accept a master) |
| field_validation | `tampered_field` | `FAIL` (R5) |
| ocr_failure | `overexposed` | `FAIL` (R2) |

Each test case stores `test_case_id, master_id, scanned_file, document_type, language,
condition, expected_master_id, expected_fields, expected_result, actual_result, status`
(+ category, file type, script). It is written to the DB and `data/manifests/test_manifest.csv`.

Augmentation creates the conditions the dataset lacks. All augmentations are
deterministic, seeded and parameter-logged (see dataset.md). On the default sample:
**202 test cases** cover every one of the 5 × 11 document-type × condition cells (≥ 2 per cell).

## 3. Test-scripting approaches

| Approach | Where |
|---|---|
| Data-driven: test cases generated from the manifest and run through the real upload + pipeline path | `scripts/run_test_suite.py`, `src/testing/runner.py` |
| Unit tests (pytest, parametrised boundaries) | `tests/unit/` |
| Integration tests through HTTP (FastAPI TestClient, isolated storage, mock OCR) | `tests/integration/` |
| Contract test of the Adobe REST workflow against a mocked transport (no transactions) | `tests/unit/test_ocr_providers.py` |
| Live Adobe tests, opt-in | `tests/adobe/` (`RUN_ADOBE_TESTS=1 pytest -m adobe`) |
| Manual / exploratory via dashboard | Scan testing + Comparison tabs |

### Automated test inventory

| Area | File | What is checked |
|---|---|---|
| Dataset extraction | `test_dataset.py` | structure, ground-truth text order, idempotent re-run, condition filter, stratified page selection |
| Manifest generation | `test_dataset.py` | columns, rows per condition, expected fields, no duplicates on regeneration |
| Image augmentation | `test_augmentation.py` | same seed → identical pixels, master untouched, different seed differs, metadata, previews |
| File hashing / security | `test_security_hashing.py` | SHA-256, safe filenames, magic bytes, size, traversal, redaction, rate limiter |
| Document matching | `test_matching.py` | correct master under 5 conditions, look-alike separation, unregistered rejection, ID-independence, page-count signal, thresholds |
| Text normalisation | `test_normalize.py` | case, whitespace, punctuation, currency, numbers, Devanagari/NFC |
| CER / WER | `test_cer_wer.py` | known values, reference implementation (200 random pairs), alignment counts, fields-only mode, reading order, tables |
| Field comparison | `test_fields.py` | exact, digit errors, value-equivalence, comb fields, tampered value hidden elsewhere on page, glued labels |
| Decision logic | `test_decision.py` | every rule, every boundary, precedence, mock label, configurable thresholds |
| OCR providers | `test_ocr_providers.py` | Adobe flow (mock HTTP), failure → error, Hindi locale warning, Extract parsing, mock determinism / no invented text / blank page |
| Master upload | `test_api_mock.py` | JSON ground truth, manual text, never overwrite, validation errors, no paths in responses |
| Scan upload | `test_api_mock.py` | image→PDF, original kept, safe filename, hash |
| Mock OCR + end-to-end matching | `test_api_mock.py` | MATCHED ≥ 0.9, MOCK_MODE label, detected condition, comparison view, unknown upload → ERROR |
| Report generation | `test_api_mock.py` | generate + run, coverage, CSV/JSON/PDF export |
| Upload & Compare | `test_workspace.py` | role validation, PDF text layer as ground truth, compare-all scoped to uploaded masters, full report sections, no-ground-truth → R9, per-file errors, re-compare |

Run: `pytest` (local; 139 tests, about 25 s; Tesseract-based tests skip automatically if Tesseract is absent). Adobe tests are deselected by default (`pytest.ini`).

## 4. Test validation

Each executed test case compares `actual_result` (decision status) with
`expected_result` and sets `status = MET | NOT_MET | NOT_RUN`. Positive tests that come out
`FAIL` or `REVIEW_REQUIRED` are **findings about the system under test** (e.g. low-light
scans failing on account numbers), not bugs in the harness. The comparison view shows
the evidence: master vs scan images, OCR vs ground truth, word diff, per-field table.

## 5. Coverage

`/api/coverage`, the Coverage tab and `reports/coverage.txt` report document-type,
condition, language, OCR-status, matching-status and decision-rule coverage; the pass/fail
distribution; accuracy by condition, document type and language; processing time by file
type; the fields with the highest error rate; matching accuracy (top-1, with/without text);
and the executed document-type × condition matrix.

Mock-mode run on the default sample (202 test cases):

```
Document type coverage: 5/5
Condition coverage: 10/10 (+ extra: overexposed, skew, tampered_field)
Language coverage: 2/2 (executed: bengali, english, hindi)
OCR status coverage: 4/5            (ERROR not reached by the suite)
Matching status coverage: 3/3
Decision-rule coverage: 5/9         (R1, R3, R6, R9 not reached by the suite; covered by unit / workspace tests)
```

R1 (Adobe failure) and R3 (wrong master accepted) are not hit by the data-driven suite on
this sample: no provider errors occurred, and the matcher never accepted a wrong master.
R6 is rare because important-field errors (R5) fire first. All three are covered by unit
tests. R1 also appears in the dashboard when an unknown document is uploaded in mock mode.

## Per-page document tests

Multi-page scans are tested with a 46-check catalog per page (see [document-tests.md](document-tests.md)),
with unit tests in `tests/unit/test_doctest.py` and an API test in `tests/integration/test_doctests_api.py`.
