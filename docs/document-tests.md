# Multi-page document tests (Tesseract and Adobe PDF Services)

Upload a multi-page scan (e.g. a phone-scanned PDF). One page is the **master** (page 1 by
default). Every page, the master included, is then OCR'd and checked with **46 test cases**.

```bash
python scripts/run_document_tests.py ~/Downloads/scan1_test.pdf ~/Downloads/scan_2.pdf ~/Downloads/scan_3.pdf
python scripts/run_document_tests.py doc.pdf --master-page 2 --ground-truth master_text.txt
```

Or use the dashboard: **Document tests** → upload one or more PDFs (or pick a whole folder) →
*Analyse master & run all page tests*. Results appear on the **Dashboard** and under one tab per
document, with a sub-tab per page.

## Testing a whole folder

```bash
python scripts/run_document_tests.py ~/Downloads/scans/                  # sub-folders included
python scripts/run_document_tests.py ~/Downloads/scans/ --dry-run        # list what would be tested
python scripts/run_document_tests.py ~/Downloads/scans/ --images separate --no-recursive
```

In the web UI use **…or a whole folder** (the browser's folder picker); the files and their relative
paths are uploaded, nothing on the server is read by path.

How a folder becomes documents:

* every **PDF** (and multi-page TIFF) is one document; its master page is the chosen page (default 1);
* **loose images** (PNG/JPG/TIFF) in the same sub-folder are combined into one document in natural
  filename order (`IMG_2` before `IMG_10`), so a folder of phone photos works like a scanned PDF:
  the first image is the master. `--images separate` / *Test each image as its own document* turns this off;
* hidden files, `__MACOSX`, `.DS_Store` and symbolic links are ignored; unsupported, empty, damaged or
  over-limit files are **skipped and listed** instead of stopping the run. A document that fails
  mid-run is marked *failed*, and the rest carry on;
* limits: 200 files and 600 MB per folder, 60 MB per file;
* all documents of a folder are matched against each other's masters, so a folder is also a
  cross-document identification test. Two copies of the same document in one folder are flagged
  (MAT-01 / rule R3 wrong master), because their master pages are identical.

The folder path is shown on the dashboard and on each document tab.

## OCR engines: the scanner app's own OCR, Tesseract, Adobe API

```bash
python scripts/run_document_tests.py ~/Downloads/scans/ --engine scan_text,tesseract   # Adobe Scan's OCR vs Tesseract
python scripts/run_document_tests.py ~/Downloads/scan_2.pdf --engine adobe
python scripts/run_document_tests.py ~/Downloads/scans/ --engine all                   # all three side by side
```

In the UI tick one or more **OCR engines** on the Document tests tab. The Adobe API box is greyed out until
`ADOBE_CLIENT_ID` and `ADOBE_CLIENT_SECRET` are in `.env` (see `docs/adobe-setup.md`; restart the server after editing it).

* **Scanner app's own OCR (`scan_text`)** is the engine to use when the subject under test is the
  scanning app (Adobe Scan). With text recognition on, Adobe Scan embeds an invisible text layer in the PDF.
  This engine reads that layer directly, with no re-OCR and no API key, so the accuracy is the app's own.
  Word boxes are mapped onto the upright page image, so layout and font-size checks still apply.
  Bold/italic are checked by text only (text-layer fonts are generic), and OCR-04 is N/A (no confidences).
  PRF-01 counts only our extraction time, because the OCR itself ran in the app.
* A PDF **without** a text layer (text recognition off, as in the three supplied scans: all 37 pages are
  images only, made by *Adobe Scan for iOS 26.11.09*) cannot be tested with this engine. If it was the only
  engine chosen the file is rejected with that explanation; otherwise the other engines run and a note says why.
  Each document tab shows the producing app and how many words its text layer holds.

* **Tesseract** (default): local, free, gives word confidences.
* **Adobe PDF Services**: per document, the upright page images are combined into **one PDF**, then sent
  through **OCR → Extract** once (not once per page), so a 12-page document uses one OCR and one Extract call.
  Word boxes come from the text layer of Adobe's OCR'd PDF, page text from Extract's reading order, and
  **font style** (bold / italic / monospace) from Extract. TYP-04/05/06 therefore check the *style* as well
  as the text for Adobe runs ("read but not bold" is reported). Adobe gives no confidence, so OCR-04 is N/A.
* **Both**: two runs per file (tagged *tesseract* / *adobe*) with identical inputs. Each page is analysed
  once (orientation, image quality, QR, visual features are engine-independent), and only the text recognition
  differs. The Dashboard then shows an **OCR engines** table and an **Engine comparison** per document
  (character / word accuracy, pass rate and verdict per page, with the better engine highlighted).
  The two runs count as one document for matching (MAT-01).
* If Adobe fails (quota, network, credentials) only the Adobe run is marked *failed*, with Adobe's error
  message (secrets redacted), and the Tesseract run still completes.
* Without a verified ground-truth profile each engine is scored against its **own** master-page OCR
  (self-consistency). Use a verified profile for a fair absolute comparison: all three supplied scans have one.

## Pipeline

1. **Master analysis.** The master page is rendered at 300 DPI, orientation-corrected and OCR'd.
   Its ground truth is, in order of preference:
   * a supplied text/JSON ground truth,
   * a *profile* matched by file SHA-256 (`data/user_documents/profiles/*.json`, git-ignored),
   * the master page's own OCR (flagged: accuracy then means agreement with the master's OCR).
2. **Test plan.** `build_profile` extracts every testable element from the master: title,
   headings, list items, bold/italic/code phrases, dates, times/durations, URLs, emails, numbers,
   identifiers/versions, symbols, citations, accented words, QR payloads, keywords, font-size
   ratios (from OCR word boxes), columns, paragraph/line counts, image-quality baseline. Each test
   case gets an *expected input*; cases whose element is absent are marked **N/A**.
3. **Every page.** Rendered → orientation (Tesseract OSD; when unsure, all four rotations are
   OCR'd and orientations whose word boxes are vertical are rejected) → Tesseract OCR with word
   boxes → image quality → matching against the masters of every document in the batch → 46 checks
   → decision table (R1–R9).
4. **Storage.** `storage/doc_runs/<run_id>/`: source file, master and page images, `plan.json`, `report.json`.

## Test catalog

| Category | Checks |
|---|---|
| Image & capture | IMG-01 readable, IMG-02 orientation, IMG-03 skew, IMG-04 sharpness, IMG-05 lighting, IMG-06 contrast, IMG-07 noise, IMG-08 completeness/crop, IMG-09 crumples/folds |
| Document matching | MAT-01 correct master ranked first, MAT-02 confidence |
| Text recognition | OCR-01 text returned, OCR-02 character accuracy, OCR-03 word accuracy, OCR-04 OCR confidence, OCR-05 keyword recall, OCR-06 letter case, OCR-07 punctuation, OCR-08 look-alike glyphs, OCR-09 junk text |
| Layout & structure | LAY-01 reading order, LAY-02 columns, LAY-03 paragraphs, LAY-04 lines, LAY-05 headings, LAY-06 list items, LAY-07 line-end hyphenation |
| Typography (font & size) | TYP-01 title, TYP-02 font-size hierarchy, TYP-03 small-font text, TYP-04 bold, TYP-05 italic, TYP-06 monospace/code, TYP-07 logo text (informational) |
| Content elements | ENT-01 dates, ENT-02 times/durations, ENT-03 URLs, ENT-04 emails, ENT-05 numbers & units, ENT-06 identifiers/versions, ENT-07 symbols, ENT-08 citations, ENT-09 QR code |
| Language | LNG-01 language & script, LNG-02 accented characters |
| Performance | PRF-01 processing time |

Thresholds are listed in `src/doctest/cases.py` (`T`) and in each case's *rule* column.

### How accuracy is measured here

* **Character / word accuracy are block-aligned (order-independent).** Each ground-truth block is
  located in the OCR text and scored on its own. A different reading order (e.g. Tesseract reading
  a 3-column card grid row by row) therefore does not count as misrecognised characters.
  Reading order is tested separately (LAY-01), and the order-sensitive full-page CER is reported
  alongside it.
* Before comparing, both texts are NFKC-normalised (so `r²` = `r2`). Line-end hyphenation in the
  OCR text is rejoined, unless the hyphenated form is a real ground-truth word (`matching-parity`).
* Important elements (dates, URLs, identifiers) feed decision rule R5: one wrong digit fails the page.

## Results on the three supplied scans (Tesseract 5.5.5, 37 pages, 1,702 test cases)

| Document | Pages | Master char. acc. | Avg test-page char. acc. | Cases PASS / WARN / FAIL / N/A |
|---|---|---|---|---|
| HP Edge AI SJSUHack handout | 12 | 99.7 % | 93.8 % | 312 / 97 / 23 / 120 |
| HBR Executive flyer | 13 | 87.2 % | 77.7 % | 295 / 78 / 82 / 143 |
| Moral Tensors and DecisionProofs | 12 | 97.2 % | 71.4 % | 226 / 126 / 140 / 60 |

Findings worth presenting:

* Tesseract reads **"AI" as "Al"** throughout the HP handout and the bullet "•" as "e"
  (OCR-06/OCR-08/ENT-07 warnings even on the master page).
* The Moral Tensors master **FAILs on one digit**: ORCID `0009-0003-…` is read as `0009-0008-…` (rule R5).
* HP page 5 is a different print ("Train & Serve Locally" vs "Serva" on the master) with
  broken strokes, which the quality detector still rates "clean". Accuracy drops to 81 %.
* Crumpled pages keep near-perfect text recognition but lose visual similarity, so matching
  confidence falls below 80 % (REVIEW_REQUIRED). Every scan3 test page is affected.
* The HBR QR code decodes on the master and only 4 of 12 test pages.
* Orientation: upside-down and sideways pages are detected and corrected (rotations 90/180/270).

## Limitations

* Ground truth for the three scans was **transcribed by Claude** from the page-1 images
  (Tesseract draft corrected visually). Verify it before quoting absolute numbers.
* Bold/italic are checked by *text* correctness of the annotated phrases; Tesseract does not
  report font style. Font size is estimated from OCR word-box heights.
* Text inside photographs, and logos, are excluded from ground truth.
* The image-quality condition label is heuristic (it missed HP page 5's broken strokes).
* Matching runs against masters in the same batch plus earlier completed runs; uploading
  documents together gives the strongest cross-document check.
* Adobe runs still use Tesseract for orientation detection (Tesseract OSD and four-way trial) before the
  pages are sent to Adobe. Image-quality, QR and matching features never depend on the OCR engine.
