# Architecture

## Components

```
                 ┌──────────────────────── web/ (dashboard, vanilla JS, no secrets) ───────────────────────┐
                 │ Dataset · Masters · Scan testing · Results · Comparison · Test cases · Coverage · Reports│
                 └───────────────────────────────────────┬────────────────────────────────────────────────┘
                                                         │ REST (JSON / multipart)
┌────────────────────────────────────────── src/api/app.py (FastAPI) ─────────────────────────────────────────┐
│ validation · rate limiting · security headers · error sanitisation · background jobs                         │
└───────┬──────────────────────┬─────────────────────────┬──────────────────────────┬──────────────────────────┘
        │                      │                         │                          │
 services/masters.py    services/scans.py        services/pipeline.py       testing/ + reports/
 register master,       validate, store original, features → OCR →          generate test cases,
 render, features,      convert image → PDF,     match → metrics →          run them, coverage,
 ground truth           page image               decision → store           CSV / JSON / PDF
        │                      │                         │
        └──────────── db.py (SQLite: masters, scans, results, test_cases, jobs) ──────────── storage/
                                                         │
                       ┌─────────────────────────────────┼───────────────────────────────┐
                 imaging/features.py             ocr/ (OCRProvider)               evaluation/
                 imaging/quality.py        AdobeOCRProvider | MockOCRProvider   normalize, edit distance,
                 matching/engine.py        (REST, backend only)                 metrics, decision, diff
```

## Upload & Compare workspace

`src/services/workspace.py` + `workspace_items` table. Uploads are tagged `master` or `test`.
`POST /api/workspace/compare` runs every uncompared test document through the pipeline as a
background job, optionally restricted to the workspace masters (`scope=workspace`).
`GET /api/results/{id}/details` assembles the report: verdict, accuracy, input model, matching
context, fields, comparison, timings. Removing an item only hides it from the list; stored
files and results are kept.

## End-to-end flow for one scan

1. **Upload** (`POST /api/scans` or `/api/test/upload-and-run`). The file is validated
   (extension allow-list, magic bytes, size limit) and stored under
   `storage/scans/<scan_id>/original/<safe_name>`. Images are converted losslessly into
   `processed/document.pdf` (PyMuPDF, physical size preserved); PDFs are copied. The
   original is never modified. `scan_id, original_filename, file_path, file_hash (SHA-256),
   page_count, upload_time, source_condition` are recorded.
2. **Features & quality.** Each page is rendered at 150 DPI. Visual/layout features (ink
   map, pHash, dHash, density grid, projection profiles, text-block grid, aspect ratio)
   are computed after background normalisation, deskew and content cropping. An
   image-quality report (brightness, contrast, sharpness, noise, skew, binarisation)
   gives a degradation score and a *detected condition*.
3. **OCR.** `OCRProvider.process_document(pdf, language)` returns an `OCRResult`. The Adobe
   provider runs token → upload → OCR → poll → download → PDF Extract. The mock provider
   simulates OCR (see metrics.md). Failures produce `ok=False` and never crash the pipeline.
4. **Matching** against every registered master (`matching/engine.py`). A visual-only
   ablation is computed as well.
5. **Comparison.** OCR text is compared with the *true* master's ground truth when it is
   known (test mode), otherwise with the matched master (if score ≥ 80 %).
6. **Decision table** (`evaluation/decision.py`) produces the status; the full result
   (match candidates, OCR metadata, metrics, per-field results, decision, raw and
   normalised OCR text, timings) is stored in `results`.

## Storage

| Location | Contents | Git |
|---|---|---|
| `data/raw/` | downloaded Parquet shards, metadata index | ignored |
| `data/masters/<id>/` | `clean.png`, `ground_truth.json` (+ `master.pdf` for synthetic) | ignored |
| `data/scanned/<id>/` | `<condition>.png` + `<condition>.json` (seed, parameters) | ignored |
| `data/holdout/` | unregistered documents for negative tests | ignored |
| `data/previews/` | before/after augmentation previews | ignored |
| `data/manifest.csv`, `data/manifests/test_manifest.csv` | manifests | committed |
| `storage/` | SQLite DB, registered masters (write-once originals), scans, OCR outputs | ignored |
| `reports/` | latest CSV / JSON / PDF / charts | ignored |

## Security controls

| Requirement | Implementation |
|---|---|
| Backend-only Adobe credentials | read from env in `src/ocr/adobe.py`; `/api/health` reports only *names* of missing variables |
| File type validation | extension allow-list **and** magic-byte check (`security.validate_upload`) |
| File size limits | `max_upload_mb` (25 MB), page limit (20), ground-truth file limit (5 MB) |
| Safe filenames | `security.safe_filename` strips directories and unusual characters |
| Path traversal | IDs are server-generated; `ensure_within` guards every storage path; files are served by ID only |
| No execution of uploads | files are only parsed as images/PDF data; nothing is executed or imported |
| Temporary-file cleanup | `services.storage.temp_dir()` context manager (`try/finally rmtree`) |
| Request validation | FastAPI form typing + explicit checks (document type, ids, languages, provider) |
| Error sanitisation | `security.sanitize_error` removes paths/secrets; unhandled errors return a generic message |
| No API keys in logs | `security.redact_secrets` on every logged error and on stored Adobe results |
| No sensitive data in responses | public views drop server paths, features, hashes of masters |
| Rate limiting | sliding-window limiter on POST/PUT/DELETE (`rate_limit_per_minute`) |
| Browser hardening | CSP `script-src 'self'`, `X-Frame-Options: DENY`, `nosniff`, no inline scripts, all text HTML-escaped |

The dashboard is a single-user local tool and has **no authentication**. Do not expose
port 8000 to a network without adding auth.

Only fictional data is used: the dataset is synthetic (CC BY 4.0) and the synthetic
documents use invented names, banks and numbers.
