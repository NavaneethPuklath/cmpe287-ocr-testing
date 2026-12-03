# Dataset

## Source

[Gritworks/docling-degraded-scan-bench](https://huggingface.co/datasets/Gritworks/docling-degraded-scan-bench)
(CC BY 4.0, v0.1.1): synthetic business/government forms rendered at 150 DPI. There are 37
source pages and 260 page images in total.

| Split | Rows | Content |
|---|---|---|
| `synthetic` | 222 | 37 pages × {clean, blur, skew, photocopy, low_light, fax} |
| `native` | 38 | degraded pages shipped with the source packs (`native:<variant>`) |

Families: bank/account statements, invoices, paystub, W-2, utility bills, CMS-1500, EOB,
lab forms, patient forms, ID/passport specimens, and Indian savings-scheme forms in
Hindi, Marathi and Bengali.

## How it is used

| Dataset concept | Project concept |
|---|---|
| `condition == clean` | master document (`data/masters/<page_id>/clean.png`) |
| `blur, skew, photocopy, low_light, fax` | scanned test documents (`data/scanned/<page_id>/<condition>.png`) |
| `page_id` | links scan → master **for evaluation only**; the matcher never receives it |
| `fields[].display_value` | ground-truth field values (what is printed on the page) |
| `language`, `script` | language coverage |

## Download

The shards embed images, so a single page cannot be fetched on its own. The downloader first
builds a metadata **index** by reading only the small metadata columns of each shard over
HTTP range requests (the image column is never transferred). It then downloads only the
shards that contain the selected pages.

```bash
python scripts/download_dataset.py --max-pages 8          # stratified: every script first, then families
python scripts/download_dataset.py --splits synthetic native
python scripts/download_dataset.py --languages hindi
python scripts/download_dataset.py --families bank_statement
python scripts/download_dataset.py --pages banking__checking_statement__p1
python scripts/download_dataset.py --conditions clean fax  # only these rows are kept on disk
python scripts/download_dataset.py --max-pages 8 --extract # download + extract in one go
```

With page or condition filters, each shard is filtered after download and saved as
`<shard>.filtered.parquet`. Network transfer is still the whole shard (~6–8 MB). Re-running
skips shards already on disk.

## Extraction

```bash
python scripts/extract_dataset_images.py
```

* writes `data/masters/<id>/clean.png` and `ground_truth.json` (fields, reading-order text, layout blocks, DocLang XML)
* writes `data/scanned/<id>/<condition>.png` and `<condition>.json` (seed, degradation parameters, transformed field boxes)
* validates each embedded image with Pillow before writing
* idempotent: files are rewritten only when their SHA-256 changes
* rebuilds `data/manifest.csv`

For dataset masters, `ground_truth_text` is the field values in reading order (top-to-bottom,
then left-to-right within a line), because the dataset has no full-page transcription.

## Synthetic masters

`python scripts/generate_synthetic_masters.py` renders two fictional documents per category
with PyMuPDF (HTML layout with HarfBuzz shaping, so Devanagari is shaped correctly):

| Category | IDs | Notes |
|---|---|---|
| Handout | `SYN_HANDOUT_001/002` | course handouts with numbered points |
| Bank letter | `SYN_BANK_001/002` | letter + transaction table + balance fields |
| Two-column magazine | `SYN_MAGAZINE_001/002` | true two-column layout, reading order left → right column |
| Structured form | `SYN_FORM_001/002` | key/value fields + table |
| Hindi/English | `SYN_HIEN_001/002` | bilingual notice, ₹ amounts, Devanagari + Latin |

These have **full-page** ground truth (exact text placed on the page) plus block boxes,
reading order, tables and fields. The script also creates the special scans:

* `data/holdout/SYN_HANDOUT_003`: unregistered handout (negative matching test)
* `data/holdout/SYN_BANK_003`: unregistered bank letter on the **same template** as the registered ones (wrong-document test)
* `data/scanned/SYN_BANK_001/tampered_field.png`: closing balance changed on the printed copy (field-validation failure)
* `data/scanned/SYN_FORM_001/overexposed.png`: ~4 % of the ink left (OCR-failure test)

## Augmentation

`python scripts/augment_dataset.py --seed 12345`

| Condition | Module | What it simulates | Key parameters saved |
|---|---|---|---|
| `wrinkled` | `src/augmentation/wrinkle.py` | crease ridges with shading + local displacement, paper unevenness | creases (centre, angle, width, depth, displacement) |
| `show_through` | `show_through.py` | mirrored, blurred reverse page bleeding through thin, tinted paper | opacity, blur σ, back-page source |
| `spine_skew` | `spine_skew.py` | page curling into the binding: bent lines, gutter compression, shadow, slight rotation | spine side, curl width, bend px, shadow, rotation |
| `faded_print` | `faded_print.py` | low toner: lightened, banded, patchy ink, thinned strokes, yellowed paper | fade, bands, erosion |
| `rotation` | `rotation.py` | crooked placement, 6–14° | angle |
| `blur, skew, photocopy, low_light, fax` | `standard.py` | dataset recipes, applied to **synthetic** masters only | as in the dataset card |

Guarantees: each output depends only on `(image, seed, severity)`. The per-image seed is
`sha256(master_id | condition | global_seed)`. The master image is never modified.
Parameters go into `<condition>.json`:

```json
{"source_master_id": "SYN_BANK_001", "condition": "wrinkled", "random_seed": 2873310121,
 "augmentation_parameters": {"severity": 0.65, "n_creases": 8, "creases": [...]}}
```

Before/after previews are written to `data/previews/<id>/<condition>.jpg`.

## Manifest

`data/manifest.csv`: one row per image (masters included, as `clean`):

`test_id, master_id, file_path, document_type, language, script, condition, expected_fields, ground_truth_path, split`

`split` is one of `synthetic`/`native` (dataset), `augmented`, `generated` (synthetic
masters), `holdout`. The generated test cases are written to `data/manifests/test_manifest.csv`.

## Limitations

* **Synthetic documents, simulated degradations.** Every dataset page and every
  degradation is generated, so results may not transfer to real scanners or phones.
* **Field-level ground truth only** for dataset pages. Static labels and boilerplate are
  not annotated, so dataset CER/WER are *field-projected* (see metrics.md). Only the
  synthetic masters support full-page CER/WER and full reading-order checks.
* **Forms only** in the dataset. Handouts, two-column magazines and the bilingual sheet
  come from our renderer, so there are only 2 masters per category.
* **Small.** 37 source pages; the default sample uses 8. Per-cell results have wide
  confidence intervals, so treat differences of a few points as noise.
* **Augmented field boxes are not transformed** (the dataset's own conditions do transform them).
* **Hindi coverage** is 4 dataset pages + 2 synthetic sheets. Marathi and Bengali are
  covered but are not "required" languages.
