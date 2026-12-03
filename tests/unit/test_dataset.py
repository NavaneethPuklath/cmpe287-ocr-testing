"""Dataset extraction and manifest generation, using a tiny Parquet file with the
real dataset schema (no network)."""
import csv
import io
import json

import pyarrow as pa
import pyarrow.parquet as pq

from src.dataset.extract import extract_rows, fields_reading_order, ground_truth_text_from_fields
from src.dataset.hf import select_pages
from src.dataset.manifest import MANIFEST_COLUMNS, build_manifest
from src.dataset.taxonomy import dataset_document_type
from tests.conftest import png_bytes, text_page


def make_parquet(path):
    fields = [{"key": "account_number", "display_value": "0005829012417", "value": "0005829012417",
               "bbox_px": [900, 100, 1000, 120], "scored": True, "comb": False},
              {"key": "borrower_name", "display_value": "JORDAN ELLIS", "value": "JORDAN ELLIS",
               "bbox_px": [90, 300, 240, 320], "scored": True, "comb": False},
              {"key": "statement_date", "display_value": "12/31/2025", "value": "2025-12-31",
               "bbox_px": [900, 130, 1000, 150], "scored": True, "comb": False}]
    rows = []
    for cond, params in (("clean", {}), ("blur", {"sigma_px": 1.8, "seed": 42}), ("fax", {"seed": 7})):
        rows.append({"file_name": f"images/bank__stmt__p1/{cond}.png", "page_id": "bank__stmt__p1", "condition": cond,
                     "pack": "banking", "document": "stmt", "family": "bank_statement", "language": "english",
                     "script": "Latin", "page": 1, "image_size_px": "[850, 1100]", "dpi": 150,
                     "degradation_params": json.dumps(params), "gt_gritworks": "", "gt_docling": "", "gt_doclang": "",
                     "n_fields": 3, "n_scored": 3, "fields": json.dumps(fields),
                     "image": {"bytes": png_bytes(text_page([f"page {cond}", "JORDAN ELLIS"])), "path": None},
                     "gt_doclang_xml": "<doclang/>"})
    pq.write_table(pa.Table.from_pylist(rows), path)


def test_extract_creates_structure_and_is_idempotent(tmp_path):
    pf = tmp_path / "raw" / "synthetic-00000-of-00001.parquet"
    pf.parent.mkdir()
    make_parquet(pf)
    data = tmp_path / "data"
    stats = extract_rows([pf], data, log=lambda *_: None)
    assert stats == {"masters_written": 1, "scans_written": 2, "unchanged": 0, "rows": 3}
    master = data / "masters" / "bank__stmt__p1"
    assert (master / "clean.png").exists()
    gt = json.loads((master / "ground_truth.json").read_text())
    assert gt["document_type"] == "bank_statement" and gt["gt_coverage"] == "fields_only"
    assert gt["ground_truth_text"].splitlines()[0] == "0005829012417"   # top of page first
    assert (data / "scanned" / "bank__stmt__p1" / "blur.png").exists()
    meta = json.loads((data / "scanned" / "bank__stmt__p1" / "blur.json").read_text())
    assert meta["source_master_id"] == "bank__stmt__p1" and meta["random_seed"] == 42
    again = extract_rows([pf], data, log=lambda *_: None)
    assert again["unchanged"] == 3 and again["masters_written"] == 0 and again["scans_written"] == 0


def test_extract_condition_filter_keeps_clean(tmp_path):
    pf = tmp_path / "s.parquet"
    make_parquet(pf)
    stats = extract_rows([pf], tmp_path / "d", conditions=["fax"], log=lambda *_: None)
    assert stats["rows"] == 2
    assert not (tmp_path / "d" / "scanned" / "bank__stmt__p1" / "blur.png").exists()


def test_manifest_generation(tmp_path):
    pf = tmp_path / "s.parquet"
    make_parquet(pf)
    data = tmp_path / "data"
    extract_rows([pf], data, log=lambda *_: None)
    rows = build_manifest(data, tmp_path, data / "manifest.csv")
    assert len(rows) == 3
    with open(data / "manifest.csv") as fh:
        reader = csv.DictReader(fh)
        assert reader.fieldnames == MANIFEST_COLUMNS
        recs = list(reader)
    assert {r["condition"] for r in recs} == {"clean", "blur", "fax"}
    assert all(r["master_id"] == "bank__stmt__p1" for r in recs)
    assert json.loads(recs[0]["expected_fields"])["account_number"] == "0005829012417"
    assert recs[0]["file_path"] == "data/masters/bank__stmt__p1/clean.png"
    # regeneration does not duplicate rows
    assert len(build_manifest(data, tmp_path, data / "manifest.csv")) == 3


def test_reading_order_groups_lines():
    fields = [{"key": "b", "value": "B", "bbox_px": [500, 100, 550, 120]},
              {"key": "a", "value": "A", "bbox_px": [50, 102, 100, 122]},
              {"key": "c", "value": "C", "bbox_px": [50, 200, 100, 220]}]
    assert [f["key"] for f in fields_reading_order(fields)] == ["a", "b", "c"]
    assert ground_truth_text_from_fields(fields) == "A B\nC"


def test_document_type_mapping():
    assert dataset_document_type("bank_statement", "banking", "english") == "bank_statement"
    assert dataset_document_type("indic_form", "indian_languages", "hindi") == "hindi_english"
    assert dataset_document_type("invoice", "ocr", "english") == "form"


def test_stratified_page_selection_covers_scripts():
    index = [{"page_id": f"en_{i}", "language": "english", "script": "Latin", "family": f"f{i % 3}"} for i in range(10)]
    index += [{"page_id": "hi_1", "language": "hindi", "script": "Devanagari", "family": "indic"}]
    pages = select_pages(index, max_pages=3)
    assert len(pages) == 3 and "hi_1" in pages
    assert select_pages(index, languages=["hindi"]) == ["hi_1"]
    _ = io
