"""Extract embedded page images from the dataset Parquet shards into a clean
master/scanned directory structure.

    data/masters/<master_id>/clean.png + ground_truth.json
    data/scanned/<master_id>/<condition>.png + <condition>.json

Idempotent: a file is rewritten only when its content hash differs.
"""
from __future__ import annotations

import io
import json
from pathlib import Path
from typing import Iterable

import pyarrow.parquet as pq
from PIL import Image

from ..security import sha256_bytes, sha256_file
from .taxonomy import dataset_document_type, normalize_language

READ_COLUMNS = ["page_id", "condition", "pack", "document", "family", "language", "script", "page",
                "image_size_px", "dpi", "degradation_params", "fields", "gt_doclang_xml", "image"]


def master_id_for(page_id: str) -> str:
    """Stable master id. Derived from page_id for *storage* only - the matcher never sees it."""
    return page_id


def condition_name(raw: str) -> str:
    return raw.replace("native:", "native_").replace(" ", "_").lower()


def fields_reading_order(fields: list[dict]) -> list[dict]:
    """Sort fields top-to-bottom, left-to-right, grouping fields on the same text line."""
    boxed = [f for f in fields if f.get("bbox_px")]
    boxed.sort(key=lambda f: ((f["bbox_px"][1] + f["bbox_px"][3]) / 2, f["bbox_px"][0]))
    lines: list[list[dict]] = []
    for f in boxed:
        yc = (f["bbox_px"][1] + f["bbox_px"][3]) / 2
        hgt = max(1.0, f["bbox_px"][3] - f["bbox_px"][1])
        if lines:
            last = lines[-1][0]["bbox_px"]
            if abs((last[1] + last[3]) / 2 - yc) < 0.5 * hgt:
                lines[-1].append(f)
                continue
        lines.append([f])
    ordered = []
    for line in lines:
        ordered.extend(sorted(line, key=lambda f: f["bbox_px"][0]))
    return ordered + [f for f in fields if not f.get("bbox_px")]


def ground_truth_text_from_fields(fields: list[dict]) -> str:
    ordered = fields_reading_order([f for f in fields if f.get("value") or f.get("display_value")])
    lines, cur, last_y = [], [], None
    for f in ordered:
        b = f.get("bbox_px") or [0, 0, 0, 0]
        yc = (b[1] + b[3]) / 2
        h = max(1.0, b[3] - b[1])
        if last_y is not None and abs(yc - last_y) >= 0.5 * h:
            lines.append(" ".join(cur))
            cur = []
        cur.append(str(f.get("value") or f.get("display_value")))
        last_y = yc
    if cur:
        lines.append(" ".join(cur))
    return "\n".join(lines)


def _norm_fields(fields: list[dict]) -> list[dict]:
    out = []
    for f in fields:
        out.append({
            "key": f.get("key"),
            "value": f.get("display_value") if f.get("display_value") is not None else f.get("value"),
            "normalized_value": f.get("value"),
            "bbox_px": f.get("bbox_px"),
            "scored": bool(f.get("scored", True)),
            "comb": bool(f.get("comb", False)),
        })
    return out


def _write_if_changed(path: Path, data: bytes) -> bool:
    if path.exists() and sha256_file(path) == sha256_bytes(data):
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_bytes(data)
    tmp.replace(path)
    return True


def _write_json_if_changed(path: Path, obj: dict) -> bool:
    return _write_if_changed(path, json.dumps(obj, indent=2, ensure_ascii=False).encode())


def extract_rows(parquet_files: Iterable[Path], data_dir: Path, conditions: Iterable[str] | None = None,
                 page_ids: Iterable[str] | None = None, log=print) -> dict:
    conds = {condition_name(c) for c in conditions} if conditions else None
    pids = set(page_ids) if page_ids else None
    stats = {"masters_written": 0, "scans_written": 0, "unchanged": 0, "rows": 0}
    for pf in sorted(parquet_files):
        table = pq.read_table(pf, columns=READ_COLUMNS)
        for row in table.to_pylist():
            cond = condition_name(row["condition"])
            if pids and row["page_id"] not in pids:
                continue
            # always keep the clean master so that scans have something to match against
            if conds and cond not in conds and cond != "clean":
                continue
            stats["rows"] += 1
            changed = _extract_row(row, cond, data_dir)
            if changed is None:
                stats["unchanged"] += 1
            elif cond == "clean":
                stats["masters_written"] += 1
            else:
                stats["scans_written"] += 1
        log(f"  extracted {pf.name}")
    return stats


def _extract_row(row: dict, cond: str, data_dir: Path) -> bool | None:
    master_id = master_id_for(row["page_id"])
    img_bytes = row["image"]["bytes"]
    # validate it really is an image (data only, never executed)
    with Image.open(io.BytesIO(img_bytes)) as im:
        im.verify()
    fields = _norm_fields(json.loads(row["fields"] or "[]"))
    language = normalize_language(row["language"])
    meta_common = {
        "page_id": row["page_id"], "pack": row["pack"], "document": row["document"], "family": row["family"],
        "page": row["page"], "dpi": row["dpi"], "image_size_px": json.loads(row["image_size_px"] or "null"),
    }
    if cond == "clean":
        folder = data_dir / "masters" / master_id
        gt = {
            "master_id": master_id,
            "document_name": f"{row['pack']} / {row['document']} (page {row['page']})",
            "document_type": dataset_document_type(row["family"], row["pack"], language),
            "language": language,
            "script": row["script"],
            "source": "dataset",
            "gt_coverage": "fields_only",
            "page_count": 1,
            "ground_truth_text": ground_truth_text_from_fields(fields),
            "fields": fields,
            "layout_metadata": {
                "image_size_px": meta_common["image_size_px"], "dpi": row["dpi"],
                "blocks": [{"bbox_px": f["bbox_px"], "text": f["value"], "key": f["key"]}
                           for f in fields_reading_order(fields) if f.get("bbox_px")],
                "tables": [], "columns": 1,
            },
            "dataset": meta_common,
            "gt_doclang_xml": row.get("gt_doclang_xml"),
        }
        a = _write_if_changed(folder / "clean.png", img_bytes)
        b = _write_json_if_changed(folder / "ground_truth.json", gt)
        return True if (a or b) else None
    folder = data_dir / "scanned" / master_id
    meta = {
        "source_master_id": master_id,
        "condition": cond,
        "origin": "dataset",
        "random_seed": json.loads(row["degradation_params"] or "{}").get("seed"),
        "augmentation_parameters": json.loads(row["degradation_params"] or "{}"),
        "language": language, "script": row["script"],
        "fields": fields,       # boxes transformed for this condition by the dataset authors
        "dataset": meta_common,
    }
    a = _write_if_changed(folder / f"{cond}.png", img_bytes)
    b = _write_json_if_changed(folder / f"{cond}.json", meta)
    return True if (a or b) else None
