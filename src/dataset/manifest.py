"""Build ``data/manifest.csv`` from the master/scanned directory tree.

One row per image (clean masters included, as the ``clean`` condition). The
manifest is regenerated from disk each time, so it never duplicates rows.
"""
from __future__ import annotations

import csv
import json
from pathlib import Path

MANIFEST_COLUMNS = ["test_id", "master_id", "file_path", "document_type", "language", "script", "condition",
                    "expected_fields", "ground_truth_path", "split"]
IMAGE_EXTS = (".png", ".jpg", ".jpeg", ".tif", ".tiff", ".pdf")


def expected_fields_map(fields: list[dict]) -> dict[str, str]:
    return {f["key"]: f["value"] for f in fields if f.get("scored", True) and f.get("value") not in (None, "")}


def _rel(path: Path, root: Path) -> str:
    try:
        return path.resolve().relative_to(root.resolve()).as_posix()
    except ValueError:
        return path.as_posix()


def _split_for(gt: dict, scan_meta: dict | None) -> str:
    if scan_meta is None:
        return "synthetic" if gt.get("source") == "dataset" else "generated"
    origin = scan_meta.get("origin")
    if origin == "dataset":
        return "native" if scan_meta["condition"].startswith("native_") else "synthetic"
    if origin == "augmentation":
        return "augmented"
    return "generated"


def build_manifest(data_dir: Path, root: Path, out_path: Path | None = None) -> list[dict]:
    rows: list[dict] = []
    masters_dir = data_dir / "masters"
    for gt_path in sorted(masters_dir.glob("*/ground_truth.json")):
        gt = json.loads(gt_path.read_text())
        mid = gt["master_id"]
        fields = json.dumps(expected_fields_map(gt.get("fields", [])), ensure_ascii=False)
        clean = next((p for p in sorted(gt_path.parent.glob("clean.*")) if p.suffix.lower() in IMAGE_EXTS), None)
        base = {"master_id": mid, "document_type": gt["document_type"], "language": gt["language"],
                "script": gt.get("script", ""), "expected_fields": fields, "ground_truth_path": _rel(gt_path, root)}
        if clean:
            rows.append({**base, "test_id": f"{mid}__clean", "file_path": _rel(clean, root),
                         "condition": "clean", "split": _split_for(gt, None)})
        for meta_path in sorted((data_dir / "scanned" / mid).glob("*.json")):
            meta = json.loads(meta_path.read_text())
            img = next((meta_path.with_suffix(e) for e in IMAGE_EXTS if meta_path.with_suffix(e).exists()), None)
            if img is None:
                continue
            rows.append({**base, "test_id": f"{mid}__{meta['condition']}", "file_path": _rel(img, root),
                         "condition": meta["condition"], "split": _split_for(gt, meta)})
    # unregistered (hold-out) documents used for negative matching tests
    for meta_path in sorted((data_dir / "holdout").glob("*/*.json")):
        meta = json.loads(meta_path.read_text())
        img = meta_path.with_suffix(".png")
        if not img.exists():
            continue
        rows.append({"test_id": f"{meta['source_master_id']}__{meta['condition']}__holdout",
                     "master_id": meta["source_master_id"], "file_path": _rel(img, root),
                     "document_type": meta.get("document_type", ""), "language": meta.get("language", ""),
                     "script": meta.get("script", ""), "condition": meta["condition"],
                     "expected_fields": json.dumps(expected_fields_map(meta.get("fields", [])), ensure_ascii=False),
                     "ground_truth_path": _rel(meta_path, root), "split": "holdout"})
    rows.sort(key=lambda r: (r["master_id"], r["condition"] != "clean", r["condition"], r["split"]))
    if out_path:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        with open(out_path, "w", newline="", encoding="utf-8") as fh:
            w = csv.DictWriter(fh, fieldnames=MANIFEST_COLUMNS)
            w.writeheader()
            w.writerows(rows)
    return rows


def read_manifest(path: Path) -> list[dict]:
    with open(path, newline="", encoding="utf-8") as fh:
        return list(csv.DictReader(fh))
