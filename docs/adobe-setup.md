# Adobe PDF Services setup

## 1. Create credentials

1. Sign in at <https://developer.adobe.com/document-services/> and choose **Get credentials**
   (free tier available), or create a project in the Adobe Developer Console and add the
   *PDF Services API* with OAuth Server-to-Server credentials.
2. Copy the **Client ID** and **Client Secret**. The Developer Console also shows the
   **Organization ID** and the technical **Account ID**.

## 2. Configure the backend

```bash
cp .env.example .env
```

```dotenv
ADOBE_CLIENT_ID=...
ADOBE_CLIENT_SECRET=...
ADOBE_ORGANIZATION_ID=...
ADOBE_ACCOUNT_ID=...
# EU region:  ADOBE_PDF_SERVICES_BASE_URL=https://pdf-services-ew.adobe.io
OCR_PROVIDER=auto        # auto = Adobe when ID+secret are present, otherwise MOCK_MODE
```

Only `ADOBE_CLIENT_ID` and `ADOBE_CLIENT_SECRET` are needed to obtain a token. The other
two are recorded for completeness and reported as missing by `check_env.py`.
`.env` is git-ignored. Never put credentials in `web/`, in `config/settings.toml`, or in
commits. Verify with:

```bash
python scripts/check_env.py      # env vars + credential-leak scan + .gitignore check
```

## 3. Run in Adobe mode

```bash
OCR_PROVIDER=adobe python scripts/run_test_suite.py --limit 5            # 5 test cases
OCR_PROVIDER=adobe uvicorn src.api.app:app --port 8000                   # dashboard badge: "Adobe PDF Services"
RUN_ADOBE_TESTS=1 pytest -m adobe tests/adobe                            # live smoke test
```

`OCR_PROVIDER=adobe` without credentials fails fast with a clear error. The app never
silently falls back to mock in that case.

## 4. Workflow implemented (`src/ocr/adobe.py`)

| Step | Request |
|---|---|
| Token | `POST {base}/token` (form: client_id, client_secret), cached until expiry |
| Upload | `POST {base}/assets` `{"mediaType": "application/pdf"}` → `PUT uploadUri` |
| OCR | `POST {base}/operation/ocr` `{"assetID", "ocrLang": "en-US", "ocrType": "searchable_image"}` |
| Poll | `GET <location header>` until `status: done / failed` (interval 2 s, timeout 240 s) |
| Download | `GET asset.downloadUri` → `storage/scans/<id>/ocr/adobe_ocr.pdf`; text layer read with PyMuPDF |
| Extract | `POST {base}/operation/extractpdf` `{"assetID": <OCR output>, "elementsToExtract": ["text","tables"]}` → poll → `content.downloadUri` (structuredData JSON) |
| Save | `adobe_extract.json` + `adobe_result.json` (credentials redacted) |

* **OCR** produces the searchable PDF, which is the text-recognition result.
* **Extract** runs on the OCR output to get elements in reading order, bounds and table
  cells. When it succeeds its reading-order text is used for comparison
  (`text_source = extract_reading_order`); otherwise the OCR text layer is used
  (`ocr_pdf_text_layer`) and a warning is recorded.
* Every HTTP step's status code is stored in `adobe_api_status` and shown in results.
  Any failure produces status **ERROR** (rule R1) with a sanitised message.

All Adobe calls go out from the backend. The browser never talks to Adobe.

## 5. Cost / transactions

Each scan uses **one OCR operation + one Extract operation** (set `run_extract = false` in
`[adobe]` to halve usage, at the cost of reading order and tables). The free tier is
limited (check your plan's monthly allowance). Use `--limit`, `--condition`,
`--document-type` or `--only-not-run` to control spend. The local test suite (`pytest`)
never calls Adobe.

## 6. Languages

Adobe OCR takes a locale (`ocrLang`). As far as we could verify, the supported list
covers major European and East-Asian languages but not Hindi, Marathi or Bengali.
`config/settings.toml [ocr.adobe_locale]` maps those to `en-US`, and the result carries a
warning. Check the current Adobe documentation and update the map if a locale is added.
Expect Devanagari/Bengali accuracy to be low; this is a legitimate test finding.

## 7. Troubleshooting

| Symptom | Likely cause |
|---|---|
| `token failed (HTTP 400/401)` | wrong client id/secret, or credentials for a different API |
| `asset_create failed (HTTP 403)` | project lacks PDF Services API, or region mismatch (set `ADOBE_PDF_SERVICES_BASE_URL`) |
| `ocr ... job timed out` | large PDF / busy service; raise `[adobe] timeout_s` |
| `PDF Extract failed, using OCR text layer` | Extract quota or unsupported content; OCR result is still used |
| Badge says MOCK MODE or "Adobe not configured" | credentials not loaded: run `check_env.py`, ensure `.env` is in the project root, restart the server |

## Using Adobe in the per-page document tests

After adding the credentials and restarting the server, the **Document tests** tab enables
*Adobe PDF Services* and *Both – compare side by side* in the **OCR engine** selector, or use
`scripts/run_document_tests.py ... --engine adobe|both`. Each document costs one OCR call and
one Extract call, whatever its page count. See `docs/document-tests.md` → *OCR engines*.
