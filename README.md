# CMPE 287 – Automated Document-Scanning & OCR Testing System

An end-to-end test system for scanned-document OCR. It registers **master documents**,
generates **degraded scans** of them, identifies which master an uploaded scan belongs
to, sends the scan to **Adobe PDF Services OCR** (or a clearly labelled mock), compares the
recognised text with the master's ground truth, and decides **PASS / WARNING / FAIL /
REVIEW_REQUIRED / ERROR** through a configurable decision table. Test cases are generated
automatically and reported with coverage statistics (CSV, JSON, PDF and a web dashboard).

Five quality dimensions are always reported separately:

| Dimension | Metrics |
|---|---|
| Document matching | match score, MATCHED / REVIEW_REQUIRED / UNMATCHED, top-1 accuracy, visual-only ablation |
| OCR recognition | CER, WER, character / word accuracy, missing / incorrect / extra words |
| Layout & reading order | reading-order accuracy (pairwise order of blocks), table-cell accuracy |
| Fields | field exact-match accuracy, field CER, important-field failures |
| Processing time | total, OCR, feature extraction, matching (ms) |

> **OCR engine.** `OCR_PROVIDER=auto` uses Adobe when credentials are set, otherwise local
> **Tesseract** when installed, otherwise the mock. Force one with `OCR_PROVIDER=adobe|tesseract|mock`.
>
> **Mock mode.** With neither Adobe nor Tesseract, everything still runs, using `MockOCRProvider`.
> Every result, report and the dashboard badge is then labelled **MOCK_MODE**. Mock text is
> *simulated* from ground truth with noise driven by measured image quality. It demonstrates
> the test system; it says nothing about Adobe's accuracy. See [docs/metrics.md](docs/metrics.md#mock-ocr-model).

## Get the code

```bash
git clone https://github.com/NavaneethPuklath/cmpe287-ocr-testing.git
git clone https://github.com/NavaneethPuklath/group7-d3-ocr-automation.git Group7_D3   # D3 results for the "Adobe Scan D3" tab
```

Keep the two folders side by side (`[d3] dir = "../Group7_D3"` in `config/settings.toml`). The repo
includes the sample dataset, ground-truth profiles, earlier test runs (`storage/`) and reports, so the
dashboard shows results right after `pip install -r requirements.txt` and starting the server.
Adobe keys go in a local `.env` (copy `.env.example`); it is never committed.

## Live results site

**https://navaneethpuklath.github.io/cmpe287-ocr-testing/** is a read-only snapshot of the
Dashboard and the Adobe Scan D3 tab (direct link to the documents results: `#d3/documents`),
hosted on GitHub Pages. After new test runs, republish it with:

```bash
scripts/publish_pages.sh
```

Uploading documents and running new tests needs the live app: deploy it free on Render with
[this link](https://render.com/deploy?repo=https://github.com/NavaneethPuklath/cmpe287-ocr-testing)
(uses `render.yaml` + `Dockerfile`: Python, Tesseract, and the D3 results cloned alongside), or run it locally (below).

## Quick start

```bash
cd cmpe287-ocr-testing
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
python scripts/prepare_data.py          # download 8-page dataset sample, render synthetic masters, augment
python scripts/run_test_suite.py        # register masters, generate + run all test cases, write reports/
uvicorn src.api.app:app --port 8000     # dashboard at http://localhost:8000
```

Tested with Python 3.15 on macOS. Any Python ≥ 3.11 should work (stdlib `tomllib`).

## Multi-page document tests (main dashboard)

Upload phone-scanned multi-page PDFs. Page 1 (configurable) is the master. It is analysed into a
**test plan of 46 checks** (image capture, matching, text recognition, layout, font/size, dates,
times, URLs, numbers, identifiers, symbols, QR, language, performance), and every page is then
OCR'd with **Tesseract** and checked. The **Dashboard** tab aggregates all documents: test cases,
accuracy, input contexts, decision table. **Document tests** has one tab per document and one
sub-tab per page. Details: [docs/document-tests.md](docs/document-tests.md).

```bash
brew install tesseract            # local OCR engine (no network, no transactions)
python scripts/run_document_tests.py ~/Downloads/scan1_test.pdf ~/Downloads/scan_2.pdf ~/Downloads/scan_3.pdf
python scripts/run_document_tests.py ~/Downloads/scans/          # or a whole folder (sub-folders, image groups)
```

## Adobe Scan D3 (Android emulator automation)

The **Adobe Scan D3** tab shows the Deliverable 3 **Documents** suite in `../Group7_D3/documents`
(set `[d3] dir` in `config/settings.toml` or `OCRTEST_D3_DIR`): 52 test cases from scan1_test, scan_2
and scan_3 (37 real captures + 15 augmented), OCR'd and scored against ground truth. It shows KPIs,
pass rate and accuracy by augmentation and document, decision-table rules, input contexts, 3D-model
coverage, and every test case with its input image and a word diff against the ground truth.

```bash
python scripts/run_adobe_android_doctests.py   # 46-check plan on Adobe Scan's output (engine scan_text)
```

## Analyse a document (main workflow)

Upload **one** document (PDF or image) on the **Analyse document** tab. The app counts its pages and
shows thumbnails; click the page to use as the **master**, then run. Every page is scanned and checked
against the master with the 46-check test plan (see *Multi-page document tests* above).
API: `POST /api/doctests/inspect` (page count + thumbnails, nothing stored), then `POST /api/doctests`
with `master_page`.

## Upload & Compare (older workflow, API only; removed from the dashboard menu)

The first dashboard tab is the everyday workflow:

1. **Upload**: pick **Master document** (the original) or **Test document** (a scan or photo). Several files can go at once.
   A master's ground truth is the text you type, a `.txt`/`.json` file, or (for a text PDF) its embedded text,
   used automatically. Optionally, Adobe OCR can create it (marked *unverified*).
2. **Compare all**: every test document is OCR'd, matched against the masters (only the ones uploaded here,
   or all registered masters) and graded.
3. **Report**: click a test document to see:
   * **Verdict**: PASS / WARNING / FAIL / REVIEW_REQUIRED / ERROR, with the decision rule and reason
   * **Accuracy**: character/word accuracy, CER, WER, missing/incorrect/extra words, field accuracy and CER, reading order, tables
   * **Input model**: test file (type, pages, hash, language, declared vs detected condition), measured image quality,
     reference master and where its ground truth came from, OCR engine settings and API steps, weights and thresholds used
   * **Matching context**: every candidate master with its score and each signal (text, visual, layout, block positions,
     page dimensions, page count), raw and scaled, plus the visual-only check
   * **Field validation**, **side-by-side comparison** with highlighted differences, and **timing**

In mock mode, a test document with no known source is simulated from the master picked by the **visual-only**
match. Text is then not used for matching, and the report says so. A master with no ground truth gives
REVIEW_REQUIRED (rule R9) rather than a made-up accuracy.

## Commands

| Task | Command |
|---|---|
| Download a stratified sample (8 pages, covers Hindi & Bengali) | `python scripts/download_dataset.py --max-pages 8` |
| Download a whole split | `python scripts/download_dataset.py --splits synthetic` |
| Download only some conditions | `python scripts/download_dataset.py --conditions clean blur fax` |
| Extract images + rebuild manifest | `python scripts/extract_dataset_images.py` |
| Render synthetic masters (+ negative-test scans) | `python scripts/generate_synthetic_masters.py` |
| Generate augmentations (wrinkle, show-through, spine skew, faded print, rotation…) | `python scripts/augment_dataset.py --seed 12345` |
| All of the above | `python scripts/prepare_data.py` |
| Run every test case (mock if no credentials) | `python scripts/run_test_suite.py` |
| Run a subset with Adobe | `python scripts/run_test_suite.py --provider adobe --condition skew --limit 5` |
| Presentation samples | `python scripts/make_presentation_samples.py` |
| Environment / credential check | `python scripts/check_env.py` |
| Per-page document tests (Tesseract) | `python scripts/run_document_tests.py file1.pdf file2.pdf` or `... path/to/folder/` |
| Unit + integration tests (no Adobe calls) | `pytest` |
| Live Adobe tests (consume transactions) | `RUN_ADOBE_TESTS=1 pytest -m adobe tests/adobe` |

## Adobe mode

```bash
cp .env.example .env      # then fill ADOBE_CLIENT_ID / ADOBE_CLIENT_SECRET (+ org / account ids)
python scripts/check_env.py
OCR_PROVIDER=adobe python scripts/run_test_suite.py --limit 5
```

Credentials are read only by the backend (`src/ocr/adobe.py`), are never sent to the browser,
and are redacted from logs and error messages. Details: [docs/adobe-setup.md](docs/adobe-setup.md).

## Project layout

```
config/settings.toml        all thresholds and weights (matching, decision table, mock model)
scripts/                    dataset download/extract, augmentation, test-suite runner, checks
src/augmentation/           wrinkle.py show_through.py spine_skew.py faded_print.py rotation.py standard.py
src/dataset/                HF index/download, Parquet extraction, manifest, taxonomy
src/synthetic/              PDF renderer for handouts, bank letters, two-column magazines, forms, Hindi/English
src/imaging/                PDF<->image, visual/layout features, image-quality + condition detection
src/ocr/                    OCRProvider, AdobeOCRProvider (REST), MockOCRProvider, factory
src/matching/               multi-signal master matching
src/evaluation/             normalisation, edit distance, metrics, decision table, diff
src/services/               master registration, scan upload, end-to-end pipeline
src/testing/                test-case generation and execution
src/reports/                coverage, charts, CSV/JSON/PDF export
src/api/app.py              FastAPI backend + static dashboard (web/)
tests/unit, tests/integration, tests/adobe
data/manifest.csv           generated manifest (dataset images themselves are git-ignored)
samples/presentation/       the seven showcase results
docs/                       architecture, dataset, test plan, Adobe setup, metrics, demo script
```

## Documentation

* [Architecture](docs/architecture.md): components, data flow, storage, security
* [Dataset](docs/dataset.md): download, extraction, augmentation, manifest, limitations
* [Test plan](docs/test-plan.md): test model, decision table, generation, coverage, automated tests
* [Metrics](docs/metrics.md): matching score, CER/WER, fields, reading order, calibration, mock model
* [Adobe setup](docs/adobe-setup.md): credentials, workflow, cost, troubleshooting
* [Demo script](docs/demo-script.md): presentation walkthrough
* [Document tests](docs/document-tests.md): 46-check per-page testing of multi-page scans with Tesseract

## API examples

```bash
# register a master with a ground-truth file
curl -F file=@letter.pdf -F document_name="Bank letter" -F document_type=bank_statement \
     -F language=english -F ground_truth_file=@letter_gt.json http://localhost:8000/api/masters

# workspace: upload masters / test documents, compare all, read the full report
curl -F role=master -F files=@original.pdf -F document_type=bank_statement http://localhost:8000/api/workspace/upload
curl -F role=test -F files=@photo1.jpg -F files=@photo2.png http://localhost:8000/api/workspace/upload
curl -F scope=workspace http://localhost:8000/api/workspace/compare          # -> {"job_id": ...}
curl http://localhost:8000/api/workspace                                     # lists + result summaries
curl http://localhost:8000/api/results/<result_id>/details                   # full report JSON

# upload a scan and run the full test (OCR -> match -> compare -> decide)
curl -F file=@scan.jpg -F language=english http://localhost:8000/api/test/upload-and-run

# optional: assert the expected master to validate matching
curl -F file=@scan.jpg -F expected_master_id=SYN_BANK_001 http://localhost:8000/api/test/upload-and-run

curl http://localhost:8000/api/coverage
curl -o report.csv "http://localhost:8000/api/reports/export?format=csv"   # also json, pdf
```

## Known limitations (summary)

See [docs/dataset.md](docs/dataset.md#limitations) and [docs/metrics.md](docs/metrics.md#limitations).

* Dataset pages have **field-level** ground truth only, so their CER/WER are field-projected, not full-page.
* Dataset contains forms only. Handouts, two-column magazines and the bilingual sheet are **synthetic** renders.
* Mock-mode numbers are simulations; text-based matching in mock mode is optimistic (see the ablation metric).
* Adobe OCR has no Hindi/Marathi/Bengali locale (as far as we could verify). Those scans use `en-US` and carry a warning.
* Matching thresholds were calibrated on this sample (37 source pages at most) and should be re-checked on new data.
