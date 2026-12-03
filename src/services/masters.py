"""Master-document registration."""
from __future__ import annotations

import json
import re
from pathlib import Path

from .. import db
from ..config import get_settings
from ..dataset.taxonomy import DOCUMENT_TYPES, normalize_language
from ..imaging.features import PageFeatures, extract_features
from ..imaging.pdf_utils import load_document_pages, pdf_text
from ..security import ValidationError, sha256_bytes, validate_upload
from .storage import abs_path, area, new_id, rel, write_once

_ID_RE = re.compile(r"^[A-Za-z0-9_\-]{3,80}$")


def parse_ground_truth_file(filename: str, data: bytes) -> dict:
    """Accept .txt (full-page text) or .json ({ground_truth_text, fields, layout_metadata})."""
    ext = Path(filename).suffix.lower()
    if len(data) > 5 * 1024 * 1024:
        raise ValidationError("Ground-truth file is larger than 5 MB")
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError as e:
        raise ValidationError("Ground-truth file must be UTF-8") from e
    if ext == ".txt":
        return {"ground_truth_text": text, "fields": [], "gt_coverage": "full_page"}
    if ext == ".json":
        try:
            obj = json.loads(text)
        except json.JSONDecodeError as e:
            raise ValidationError(f"Invalid JSON ground truth: {e.msg}") from e
        if not isinstance(obj, dict):
            raise ValidationError("JSON ground truth must be an object")
        fields = obj.get("fields") or obj.get("expected_fields") or []
        if isinstance(fields, dict):
            fields = [{"key": k, "value": str(v), "scored": True} for k, v in fields.items()]
        if not isinstance(fields, list):
            raise ValidationError("'fields' must be a list or an object")
        fields = [{"key": str(f.get("key")), "value": str(f.get("value", "")), "scored": bool(f.get("scored", True)),
                   "comb": bool(f.get("comb", False)), "bbox_px": f.get("bbox_px")} for f in fields if isinstance(f, dict)]
        return {"ground_truth_text": str(obj.get("ground_truth_text") or obj.get("text") or ""),
                "fields": fields, "layout_metadata": obj.get("layout_metadata") or {},
                "gt_coverage": obj.get("gt_coverage") or ("full_page" if obj.get("ground_truth_text") else "fields_only")}
    raise ValidationError("Ground-truth file must be .txt or .json")


def register_master(*, file_bytes: bytes, filename: str, document_name: str, document_type: str, language: str,
                    script: str | None = None, ground_truth: dict | None = None, master_id: str | None = None,
                    source: str = "upload") -> dict:
    s = get_settings()
    ext = validate_upload(filename, file_bytes, s.app["allowed_extensions"], s.app["max_upload_mb"])
    if document_type not in DOCUMENT_TYPES:
        raise ValidationError(f"document_type must be one of: {', '.join(DOCUMENT_TYPES)}")
    if not document_name or len(document_name) > 200:
        raise ValidationError("document_name is required (max 200 characters)")
    if master_id and not _ID_RE.match(master_id):
        raise ValidationError("master_id may only contain letters, digits, '_' and '-'")
    master_id = master_id or new_id("MST")
    if db.fetch_one("SELECT master_id FROM masters WHERE master_id=?", (master_id,)):
        raise ValidationError(f"Master '{master_id}' already exists; originals are never overwritten")
    gt = dict(ground_truth or {"ground_truth_text": "", "fields": [], "gt_coverage": "full_page"})
    folder = area("masters", master_id)
    original = write_once(folder / f"original.{ext}", file_bytes)      # never overwritten
    gt_source = gt.get("gt_source") or ("provided" if (gt.get("ground_truth_text") or gt.get("fields")) else "none")
    if gt_source == "none" and ext == "pdf":
        # born-digital master PDF: its embedded text layer is an exact ground truth
        embedded = pdf_text(original).strip()
        if len(embedded) >= 20:
            gt.update({"ground_truth_text": embedded, "gt_coverage": "full_page"})
            gt_source = "pdf_text_layer"
    pages = load_document_pages(original, max_pages=s.app["max_pdf_pages"])
    if not pages:
        raise ValidationError("Document has no pages")
    render = folder / "page_1.png"
    pages[0].save(render)
    feats = [extract_features(p).to_dict() for p in pages]
    layout = dict(gt.get("layout_metadata") or {})
    layout.setdefault("image_size_px", [pages[0].width, pages[0].height])
    layout["page_sizes_px"] = [[p.width, p.height] for p in pages]
    layout["gt_source"] = source if source in ("dataset", "synthetic") else gt_source
    lang = normalize_language(language)
    row = {
        "master_id": master_id, "document_name": document_name, "document_type": document_type,
        "language": lang, "script": script or ("Devanagari" if lang in ("hindi", "marathi") else "Latin"),
        "page_count": len(pages), "original_file_path": rel(original), "render_path": rel(render),
        "ground_truth_text": gt.get("ground_truth_text", ""), "gt_coverage": gt.get("gt_coverage", "full_page"),
        "expected_fields": gt.get("fields", []), "layout_metadata": layout, "features": feats,
        "source": source, "file_hash": sha256_bytes(file_bytes), "created_at": db.now_iso(),
    }
    db.insert("masters", row)
    return get_master(master_id)


def register_from_data_folder(folder: Path) -> dict | None:
    """Register a prepared master folder (data/masters/<id>) if not registered yet."""
    gt = json.loads((folder / "ground_truth.json").read_text())
    if db.fetch_one("SELECT master_id FROM masters WHERE master_id=?", (gt["master_id"],)):
        return None
    src = folder / "master.pdf" if (folder / "master.pdf").exists() else folder / "clean.png"
    return register_master(
        file_bytes=src.read_bytes(), filename=src.name, document_name=gt["document_name"],
        document_type=gt["document_type"], language=gt["language"], script=gt.get("script"),
        ground_truth={"ground_truth_text": gt["ground_truth_text"], "fields": gt.get("fields", []),
                      "layout_metadata": gt.get("layout_metadata", {}), "gt_coverage": gt.get("gt_coverage")},
        master_id=gt["master_id"], source=gt.get("source", "dataset"))


def register_all_prepared(data_dir: Path | None = None) -> dict:
    data_dir = data_dir or get_settings().data_dir
    added, existing = [], 0
    for gt_path in sorted((data_dir / "masters").glob("*/ground_truth.json")):
        r = register_from_data_folder(gt_path.parent)
        if r:
            added.append(r["master_id"])
        else:
            existing += 1
    return {"registered": len(added), "already_registered": existing, "master_ids": added}


def get_master(master_id: str, include_features: bool = False) -> dict | None:
    m = db.fetch_one("SELECT * FROM masters WHERE master_id=?", (master_id,))
    if m and not include_features:
        m.pop("features", None)
    return m


def list_masters() -> list[dict]:
    rows = db.fetch_all("SELECT master_id, document_name, document_type, language, script, page_count, source, "
                        "gt_coverage, created_at, expected_fields FROM masters ORDER BY master_id")
    for r in rows:
        r["field_count"] = len(r.pop("expected_fields") or [])
    return rows


def master_candidates(master_ids: list[str] | None = None) -> list:
    """All registered masters, or only ``master_ids`` when given."""
    from ..matching.engine import MasterCandidate

    out = []
    sql = "SELECT master_id, document_name, page_count, features, ground_truth_text, gt_coverage FROM masters"
    params: list = []
    if master_ids is not None:
        if not master_ids:
            return []
        sql += f" WHERE master_id IN ({','.join('?' for _ in master_ids)})"
        params = list(master_ids)
    for m in db.fetch_all(sql, params):
        out.append(MasterCandidate(m["master_id"], m["page_count"], [PageFeatures.from_dict(f) for f in m["features"]],
                                   m["ground_truth_text"] or "", m["gt_coverage"] or "full_page", m["document_name"]))
    return out


def public_master(m: dict) -> dict:
    """Master metadata for API responses (no server paths)."""
    out = {k: v for k, v in m.items() if k not in ("original_file_path", "render_path", "features", "file_hash")}
    out["original_filename"] = Path(m.get("original_file_path") or "").name
    return out


def master_image_path(master_id: str) -> Path | None:
    m = db.fetch_one("SELECT render_path FROM masters WHERE master_id=?", (master_id,))
    return abs_path(m["render_path"]) if m else None

