# Metrics

All thresholds and weights live in `config/settings.toml`.

## 1. Document matching

```
final_match_score = 0.40·text + 0.30·visual + 0.20·layout + 0.10·page_count
```

| Signal | Computation (`src/matching/engine.py`, `src/imaging/features.py`) |
|---|---|
| **text** | character-trigram overlap between OCR text and master ground truth. Each trigram is weighted by `1/df^1.5` (df = number of registered masters containing it), so shared template text counts little and distinctive values count most. Full-page masters use F1 of weighted recall/precision; field-only masters use weighted recall. |
| **visual** | `0.6·corr(blurred ink map 48×64) + 0.2·pHash similarity + 0.2·dHash similarity`, after background normalisation, contrast stretch, artefact removal, deskew (±15°) and content crop |
| **layout** | `(0.35·density-grid corr + 0.30·row/col profile corr + 0.35·text-block grid Dice) · aspect_ratio_similarity²`. Covers page dimensions and text-block positions |
| **page_count** | `min(pages)/max(pages)` |

Raw similarities are rescaled to `clip((s − floor)/(ceiling − floor), 0, 1)`:

| Signal | floor | ceiling | Why (measured on the sample) |
|---|---|---|---|
| text | 0.25 | 0.75 | impostor median ≈ 0.10 (max 0.56 for a same-template form); true master ≥ 0.40 even under heavy noise |
| visual | 0.45 | 0.92 | unrelated pages ≈ 0.53; degraded true pages mostly ≥ 0.6 |
| layout | 0.45 | 0.92 | same pattern as visual |

| Score | Status | Confidence |
|---|---|---|
| ≥ 0.90 | MATCHED | HIGH |
| 0.80 – 0.8999 | REVIEW_REQUIRED | MEDIUM |
| < 0.80 | UNMATCHED | LOW |

If OCR fails (no text), the text weight is redistributed over the other signals and the
result is flagged `text_signal_missing`. **`page_id` and file names are never inputs.**
The unit test `test_matching_ignores_identifiers` renames every master and checks that the scores do not change.

Matching quality is reported as **top-1 accuracy** (correct master ranked first),
**accepted & correct** (top-1 correct *and* score ≥ 0.80), the rejection rate of
unregistered documents, and **top-1 without the text signal** (an honest figure in mock mode, see below).

## 2. Text normalisation

`src/evaluation/normalize.py`: NFC → unify line breaks → ASCII quotes/dashes → casefold →
strip punctuation at token edges only (so `$1,234.56`, `12/31/2025`, `₹ 500.00`, `APT-3B`
survive) → collapse whitespace. Devanagari is preserved. Raw and normalised OCR text are both stored.

## 3. OCR recognition

```
CER = Levenshtein(gt_chars, ocr_chars) / len(gt_chars)
WER = (S + D + I) / N_gt_words          (word alignment with back-trace)
character_accuracy = max(0, 1 − CER)    word_accuracy = max(0, 1 − WER)
missing words = D   incorrect words = S   extra words = I
```

* **full_page** masters (synthetic): computed over the whole normalised page.
* **fields_only** masters (dataset): each field value is located in the OCR text by
  semi-global (substring) edit distance; CER/WER are summed over field values only
  ("field-projected"). Labels and boilerplate that OCR also returns are not counted as
  extra words, because they are not in the ground truth.

Levenshtein is vectorised with NumPy (row recurrence via a cumulative minimum).

## 4. Fields

* Located with context. For full-page masters the field is searched together with the
  label words printed before it ("closing balance $4,800.95"), and only the OCR words
  aligned to the value are compared. A value that also appears elsewhere on the page,
  such as the same amount in a table, therefore cannot hide an error.
* `exact_match` when normalised CER ≤ `important_field_max_cer` (0). Important fields may
  also pass as **value-equivalent**: identical after dropping only currency symbols,
  thousands separators and spaces (`$4,800.95` = `4800.95`, but `$l61.21` ≠ `$161.21`).
* Field accuracy = exact matches / scored fields. Field CER = mean per-field CER.
* **Important fields**: keys containing `account, acct, date, amount, balance, total, ifsc,
  routing, due`. Any important-field error triggers rule R5 (FAIL), whatever the overall accuracy.

## 5. Layout

* **Reading-order accuracy**: each ground-truth unit (synthetic: text block in reading
  order; dataset: field) is located in the OCR text. The score is the fraction of unit
  pairs that appear in the correct relative order (Kendall concordance). A two-column page
  read straight across scores below 1.
* **Table accuracy**: share of ground-truth table cells recovered exactly, using Adobe
  Extract table cells when available, otherwise searching the OCR text (`table_method` says which).

## 6. Processing time

`processing_time_ms` (end-to-end), `ocr_time_ms`, `feature_time_ms`, `matching_time_ms`.
The Adobe API status of every step (token, upload, submit, poll, download, extract) is stored as `adobe_api_status`.

## 7. Decision table

See `src/evaluation/decision.py` and [test-plan.md](test-plan.md#decision-table). OCR accuracy
for the decision is `character_accuracy` (configurable via `accuracy_metric`).

## Mock OCR model

`MockOCRProvider` is used when no Adobe credentials are configured, or when `OCR_PROVIDER=mock` is set.

1. Measures image quality from pixels (`imaging/quality.py`). Degradation = `1 − Π(1 − wᵢ·cᵢ)`
   over blur, darkness, contrast loss, noise, skew and binarisation. Measured means on the
   sample: clean 0.08, show-through 0.11, skew 0.17, photocopy 0.24, spine skew 0.30,
   rotation 0.37, fax 0.48, blur 0.73, faded 0.77, low light 0.91.
2. Simulated CER = `0.002 + 0.18·degradation²`, ×1.6 for non-Latin scripts.
3. Takes the transcript of the scan's **source document** (known for dataset/test files via
   provenance, or via the file hash when a prepared file is uploaded through the UI). It
   applies seeded OCR-like errors (0↔O, 1↔l, rn↔m, dropped characters, merged words,
   Devanagari matra swaps).
4. Pages with ink ratio < 0.002 return empty text.
5. Uploads with no known source: if the **visual-only** match (no text) picks a master with
   score ≥ 0.80 and that master has ground truth, its text is the transcript
   (`mock_transcript_source = visual_match`). The final match then uses only visual, layout and page
   signals, so the simulated text cannot influence matching. Otherwise the result is **ERROR**
   ("no transcript"): the mock never invents text.

Consequences to keep in mind:

* Mock accuracy numbers are a model of OCR behaviour, not Adobe measurements.
* Text-based matching in mock mode is **optimistic**, because the simulated text comes
  from the true source document. Use `top1_accuracy_without_text_signal` (visual +
  layout only, 92.9 % on the sample) as the non-circular matching figure. Visual
  similarity is always computed from the real pixels.

## Calibration notes

Measured on the 8-page sample plus 10 synthetic masters (202 test cases):

| Condition | Visual sim., true master (mean) | Top-1 (visual + layout only) |
|---|---|---|
| clean, show-through, low light, photocopy | 0.93 – 1.00 | 17–18 / 18 |
| blur, skew, rotation, fax, wrinkled | 0.88 – 0.92 | 16–17 / 18 |
| faded print | 0.77 | 15–18 / 18 |
| spine skew | 0.70 | 13–14 / 18 |

Same-template documents (two handouts, two bank letters) are nearly identical visually
(impostor visual similarity up to 0.94). The rarity-weighted text signal is what separates them.

## Limitations

* Calibrated on a small, synthetic sample. Re-check floors/ceilings on new data.
* Spine skew and faded print are the hardest conditions for visual matching.
* Dataset CER/WER are field-projected and therefore not comparable with full-page CER.
* The condition detector is a heuristic label for display. It does not detect wrinkle or
  show-through, and labels spine skew as `skew`.
