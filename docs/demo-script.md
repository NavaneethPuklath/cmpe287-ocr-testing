# Demo script (≈ 12 minutes)

Preparation (before class):

```bash
source .venv/bin/activate
python scripts/prepare_data.py                 # once
python scripts/run_test_suite.py               # fills results, reports/
python scripts/make_presentation_samples.py    # samples/presentation/
uvicorn src.api.app:app --port 8000
```

If you have Adobe credentials, also run `OCR_PROVIDER=adobe python scripts/run_test_suite.py --limit 10`
so that at least some real Adobe results are available. **Say out loud which mode each number comes from.**

## 0. Upload & Compare (opening), 2 min

* **Upload & Compare tab** → choose *Master document*, upload a text PDF or an image with its text (e.g.
  `data/masters/SYN_BANK_001/master.pdf`: ground truth is read from the PDF automatically).
* Choose *Test document*, upload 2–3 scans (e.g. `data/scanned/SYN_BANK_001/skew.png`, `.../low_light.png`, `.../fax.png`).
* **Compare all** (scope: only masters uploaded here) → results table → click a row and walk through the
  report: verdict → accuracy → input model → matching context (why this master won) → fields → diff.

## 1. Problem & test model (topic 1), 2 min

* Slide: input factors (document type × condition × language × format × registry state).
* Show `docs/test-plan.md` decision table, then **Coverage tab → Decision table** with hit counts.
* Point out: important-field rule (R5) overrides a high overall score.

## 2. Test generation & augmentation (topic 2), 3 min

* **Dataset tab**: dataset status, conditions available, counts.
* Show a before/after preview from `data/previews/SYN_MAGAZINE_001/spine_skew.jpg` and the
  matching `data/scanned/SYN_MAGAZINE_001/spine_skew.json` (seed + parameters).
* Re-run `python scripts/augment_dataset.py` → "written=0 unchanged=…" shows determinism.
* **Test cases tab**: 202 generated cases, categories, expected results.

## 3. Test scripting (topic 3), 2 min

* Terminal: `pytest` (123 passed, Adobe tests deselected).
* Explain the three layers: unit, HTTP integration with mock OCR, opt-in live Adobe.
* Live: **Scan testing tab** → upload `data/scanned/banking__checking_statement__p1/low_light.png`
  (a prepared file is recognised by hash, so the mock has its transcript) → show matched master, confidence, metrics.

## 4. Test validation (topic 4), 3 min

Walk through `samples/presentation/README.md`. Open each in the **Comparison** view (Test cases tab → click row):

| Sample | What to point at |
|---|---|
| 1 clean bank letter | PASS, 100 % match |
| 2 skewed statement | detected condition "skew", still MATCHED |
| 3 low-light statement | text mostly right, but account/date fields wrong → FAIL (R5): expectation NOT_MET = finding |
| 4 Hindi/English | Devanagari preserved through normalisation; in Adobe mode expect locale warning |
| 5 wrong-document (look-alike bank letter, not registered) | visually ~identical to registered letters, but rarity-weighted text keeps score < 80 % → REVIEW_REQUIRED |
| 6 OCR failure (over-exposed) | empty OCR → FAIL (R2) |
| 7 tampered balance | 99 % char accuracy, but closing_balance wrong → FAIL (R5); field table highlights it |

## 5. Coverage (topic 5), 2 min

* **Coverage tab**: 5/5 types, 10/10 conditions, 2/2 languages, matrix fully green.
* Charts: accuracy by condition (low light / blur / faded weakest), WER by language (Hindi highest).
* Honest gaps: decision rules R1, R3, R6 not reached by the data-driven suite (covered by unit tests).
  Matching top-1 is 100 % with text, 92.9 % visual-only.
* **Reports tab**: download CSV (one row per test case) and the PDF report.

## Talking points on limitations

* Synthetic data, simulated degradations, field-only ground truth for dataset pages.
* Mock mode ≠ Adobe; text-based matching in mock mode is optimistic, hence the ablation figure.
* Small sample, so thresholds should be re-calibrated on real scans.
