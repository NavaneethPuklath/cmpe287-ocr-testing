"""Multi-page document test runs.

For every uploaded PDF the master page (page 1 by default) is analysed first and turned
into a profile + test plan. Then every page (the master page too, as a baseline) is OCR'd
with Tesseract, matched against the masters of *all* runs in the batch, and evaluated
with the full test-case catalog and the decision table.
"""
from __future__ import annotations

import json
import os
import pickle
import tempfile
import time
from pathlib import Path

from PIL import Image

from .. import db
from ..config import get_settings
from ..evaluation.decision import DECISION_TABLE, DecisionInput, decide
from ..evaluation.diff import word_diff
from ..imaging.features import PageFeatures
from ..imaging.pdf_utils import load_image_pages, render_pdf_pages
from ..matching.engine import MasterCandidate, match_document
from ..ocr import tesseract
from ..security import ValidationError, sanitize_error, sha256_bytes, validate_upload
from ..services.storage import area, new_id, write_once
from . import adobe_engine, text_layer
from .adobe_engine import AdobeUnavailable, UprightPdf
from .analysis import analyse_page
from .cases import CATALOG, CATEGORIES, build_profile, evaluate_page, test_plan

PROFILE_DIRS = ["data/user_documents/profiles"]
DISPLAY_WIDTH = 1400
ADOBE_PROVIDER = None        # tests inject a provider with a fake transport; None = real Adobe from .env

SCHEMA = """
CREATE TABLE IF NOT EXISTS doc_runs (
    run_id TEXT PRIMARY KEY,
    document_name TEXT,
    filename TEXT,
    file_hash TEXT,
    page_count INTEGER,
    master_page INTEGER,
    engine TEXT,
    status TEXT,
    progress REAL,
    message TEXT,
    created_at TEXT,
    summary TEXT,
    folder TEXT,
    ocr_engine TEXT
);
"""


def _ensure_table():
    with db.tx() as c:
        c.executescript(SCHEMA)
        cols = {row[1] for row in c.execute("PRAGMA table_info(doc_runs)")}
        for col in ("folder", "ocr_engine"):           # databases created before these features
            if col not in cols:
                c.execute(f"ALTER TABLE doc_runs ADD COLUMN {col} TEXT")


def find_profile(file_hash: str, filename: str) -> dict | None:
    root = get_settings().root
    for d in PROFILE_DIRS:
        for p in sorted((root / d).glob("*.json")):
            try:
                prof = json.loads(p.read_text())
            except ValueError:
                continue
            if prof.get("match", {}).get("sha256") == file_hash:
                return prof
    return None


def run_dir(run_id: str) -> Path:
    return area("doc_runs", run_id)


def _save_display(img, path: Path) -> None:
    im = img.copy()
    if im.width > DISPLAY_WIDTH:
        im = im.resize((DISPLAY_WIDTH, int(im.height * DISPLAY_WIDTH / im.width)))
    im.convert("RGB").save(path, format="JPEG", quality=82)


# --------------------------------------------------------------------------- create

def create_runs(files: list, master_page: int = 1, language: str = "english",
                ground_truth: dict | None = None, skipped: list | None = None, engine="tesseract",
                notes: list | None = None) -> list[str]:
    """``files``: (name, bytes) tuples or FolderDocument objects. When ``skipped`` is a list, invalid
    files are recorded there and the rest still run (folder mode); otherwise the first invalid file raises."""
    if not tesseract.available():
        raise ValidationError("Tesseract is not installed on the server (brew install tesseract)")
    s = get_settings()
    _ensure_table()
    if ground_truth and len(files) > 1:
        raise ValidationError("Ground truth can only be supplied with a single document")
    engines = parse_engines(engine)
    if "adobe" in engines and ADOBE_PROVIDER is None and not adobe_engine.adobe_status()["configured"]:
        raise ValidationError("Adobe PDF Services is not configured: add ADOBE_CLIENT_ID and ADOBE_CLIENT_SECRET "
                              "to .env and restart the server (see docs/adobe-setup.md)")
    ids = []
    for item in files:
        if isinstance(item, tuple):
            name, data, upload_name, rel_folder = item[0], item[1], item[0], None
        else:
            name, data, upload_name, rel_folder = item.name, item.data, item.filename, item.folder
        try:
            ext = validate_upload(upload_name, data, s.app["allowed_extensions"], max(s.app["max_upload_mb"], 60))
            pages = _count_pages(data, ext)
            if not 1 <= master_page <= pages:
                raise ValidationError(f"master page {master_page} does not exist ({pages} page(s))")
        except ValidationError as e:
            if skipped is None:
                raise ValidationError(f"{name}: {e}") from e
            skipped.append({"path": name, "reason": str(e)})
            continue
        fh = sha256_bytes(data)
        prof = ground_truth or find_profile(fh, name)
        layer = text_layer.inspect(data, ext)
        file_engines = list(engines)
        if "scan_text" in file_engines and not layer["words"]:
            msg = ("no embedded text layer" + (f" (made by {layer['producer']})" if layer["producer"] else "")
                   + ". The scanner app's text recognition was off; in Adobe Scan turn on text recognition and "
                     "rescan to test its OCR")
            file_engines.remove("scan_text")
            if not file_engines:                       # nothing left to run for this file
                if skipped is None:
                    raise ValidationError(f"{name}: {msg}")
                skipped.append({"path": name, "reason": msg})
                continue
            if notes is not None:                      # other engines still run; tell the user
                notes.append({"path": name, "reason": msg})
        for eng in file_engines:
            run_id = new_id("DOC")
            folder = run_dir(run_id)
            write_once(folder / f"source.{ext}", data)
            (folder / "input.json").write_text(json.dumps({"language": language, "ground_truth": prof,
                                                           "text_layer": layer}, ensure_ascii=False))
            label = {"tesseract": f"tesseract {tesseract.version() or ''}".strip(),
                     "adobe": "Adobe PDF Services (OCR + Extract)",
                     "scan_text": f"Embedded text layer ({layer['producer'] or 'scanner app'})"}[eng]
            db.insert("doc_runs", {"run_id": run_id, "folder": rel_folder, "ocr_engine": eng,
                                   "document_name": (prof or {}).get("document_name") or Path(name).stem,
                                   "filename": name, "file_hash": fh, "page_count": pages, "master_page": master_page,
                                   "engine": label, "status": "queued",
                                   "progress": 0.0, "message": "waiting", "created_at": db.now_iso(), "summary": None})
            ids.append(run_id)
    return ids


ENGINE_ALIASES = {"both": ["tesseract", "adobe"], "all": ["scan_text", "tesseract", "adobe"]}


def parse_engines(engine) -> list[str]:
    """'tesseract' | 'adobe' | 'scan_text' | 'both' | 'all' | comma list | list -> ordered unique engines."""
    items = engine if isinstance(engine, (list, tuple)) else str(engine or "tesseract").split(",")
    out: list[str] = []
    for it in (x.strip().lower() for x in items if str(x).strip()):
        for e in ENGINE_ALIASES.get(it, [it]):
            if e not in adobe_engine.ENGINES:
                raise ValidationError(f"unknown OCR engine '{e}' (use scan_text, tesseract, adobe, both or all)")
            if e not in out:
                out.append(e)
    if not out:
        raise ValidationError("choose at least one OCR engine")
    return out


THUMB_PX = 260          # longest side of the page-picker thumbnails
MAX_INSPECT_PAGES = 200


def inspect_document(filename: str, data: bytes) -> dict:
    """Page count + thumbnails of one uploaded document (the master-page picker). Stores nothing."""
    import base64
    import io

    s = get_settings()
    ext = validate_upload(filename, data, s.app["allowed_extensions"], max(s.app["max_upload_mb"], 60))
    n = _count_pages(data, ext)
    if n > MAX_INSPECT_PAGES:
        raise ValidationError(f"the document has {n} pages; the limit is {MAX_INSPECT_PAGES}")

    def thumb(img: Image.Image) -> str:
        img = img.convert("RGB")
        img.thumbnail((THUMB_PX, THUMB_PX))
        buf = io.BytesIO()
        img.save(buf, "JPEG", quality=70)
        return "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode()

    pages, producer, text_words = [], None, 0
    if ext == "pdf":
        import pymupdf
        with pymupdf.open(stream=data, filetype="pdf") as doc:
            producer = (doc.metadata or {}).get("producer") or None
            for page in doc:
                zoom = THUMB_PX / max(page.rect.width, page.rect.height)
                pix = page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), colorspace=pymupdf.csRGB, alpha=False)
                text_words += len(page.get_text("words"))
                pages.append({"page": page.number + 1, "width_pt": round(page.rect.width), "height_pt": round(page.rect.height),
                              "thumbnail": thumb(Image.frombytes("RGB", (pix.width, pix.height), pix.samples))})
    else:
        from PIL import ImageSequence
        with Image.open(io.BytesIO(data)) as im:
            for i, frame in enumerate(ImageSequence.Iterator(im), start=1):
                pages.append({"page": i, "width_px": frame.width, "height_px": frame.height, "thumbnail": thumb(frame)})
    return {"filename": filename, "type": ext, "pages": n, "producer": producer,
            "text_layer_words": text_words if ext == "pdf" else None, "page_list": pages}


def _count_pages(data: bytes, ext: str) -> int:
    import io

    import pymupdf
    from PIL import Image

    try:
        if ext == "pdf":
            with pymupdf.open(stream=data, filetype="pdf") as doc:
                return doc.page_count
        with Image.open(io.BytesIO(data)) as im:
            return getattr(im, "n_frames", 1)
    except Exception as e:                              # corrupt file
        raise ValidationError("file could not be opened (damaged or not a real document)") from e


# Page size limits. Defaults keep full quality; small hosts (e.g. a 512 MB free tier) lower them:
#   OCRTEST_DOC_DPI      render resolution for PDF pages (default 300)
#   OCRTEST_MAX_PAGE_PX  longest side of any page image in pixels, 0 = no limit (default 0)
DOC_DPI = int(os.environ.get("OCRTEST_DOC_DPI", "300"))
MAX_PAGE_PX = int(os.environ.get("OCRTEST_MAX_PAGE_PX", "0"))


def _limit(page):
    if MAX_PAGE_PX and max(page.size) > MAX_PAGE_PX:
        scale = MAX_PAGE_PX / max(page.size)
        dpi = page.info.get("dpi", (DOC_DPI, DOC_DPI))
        page = page.resize((max(1, round(page.width * scale)), max(1, round(page.height * scale))), Image.LANCZOS)
        page.info["dpi"] = (dpi[0] * scale, dpi[1] * scale)
    return page


def _pages(run: dict):
    """Yield the document's pages one at a time, so only one page image is in memory."""
    folder = run_dir(run["run_id"])
    src = next(folder.glob("source.*"))
    if src.suffix == ".pdf":
        import pymupdf
        with pymupdf.open(src) as doc:
            for page in doc:
                pix = page.get_pixmap(dpi=DOC_DPI, colorspace=pymupdf.csRGB, alpha=False)
                img = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
                del pix
                img.info["dpi"] = (DOC_DPI, DOC_DPI)
                yield _limit(img)
    else:
        for p in load_image_pages(src):
            yield _limit(p)


def _update(run_id: str, **vals) -> None:
    if "summary" in vals and not isinstance(vals["summary"], str):
        vals["summary"] = json.dumps(vals["summary"])
    db.update("doc_runs", "run_id", run_id, vals)


# --------------------------------------------------------------------------- process

def process_runs(run_ids: list[str], progress=None) -> None:
    """Analyse every unique file once (Tesseract: orientation, quality, features, OCR), send it to
    Adobe once when an Adobe run needs it, then evaluate each run with its own engine's text."""
    s = get_settings()
    runs = [get_run(r) for r in run_ids]
    groups: dict[str, list[dict]] = {}
    for r in runs:
        groups.setdefault(r["file_hash"], []).append(r)
    total = sum(g[0]["page_count"] for g in groups.values()) + sum(r["page_count"] for r in runs)
    done = 0

    def tick(msg):
        nonlocal done
        done += 1
        if progress:
            progress(min(1.0, done / max(1, total)), msg)

    with tempfile.TemporaryDirectory(prefix="docruns_") as tmp:
        infos, masters = {}, {}
        # Phase 1: analyse each unique document and build every run's master profile + test plan
        for h, group in groups.items():
            try:
                infos[h] = _analyse_document(group, Path(tmp) / h[:16], tick)
            except Exception as e:                      # one bad document must not stop a folder run
                for r in group:
                    _update(r["run_id"], status="failed", message=sanitize_error(e))
                done += sum(r["page_count"] for r in group)
                continue
            for r in group:
                try:
                    masters[r["run_id"]] = _build_master(r, infos[h])
                except Exception as e:
                    _update(r["run_id"], status="failed", message=_error_text(e))
                    done += r["page_count"]

        # matching candidates: one per unique document (two engines on one file are the same document)
        # matching candidates: one per *document*. Runs of one file under several engines, and different
        # scans that share a verified ground truth (same document name), are the same document.
        canonical, candidates, by_doc = {}, [], {}
        for r in runs:
            if r["run_id"] in masters:
                by_doc.setdefault(document_identity(r), []).append(r)
        for key, group in by_doc.items():
            head = group[0]
            m = masters[head["run_id"]]
            candidates.append(MasterCandidate(head["run_id"], 1, [m["analysis"]["features"]],
                                              m["profile"]["ground_truth_text"], "full_page",
                                              m["profile"]["document_name"] or head["run_id"]))
            for r in group:
                canonical[r["run_id"]] = head["run_id"]
        candidates += _previous_master_candidates(exclude=set(by_doc))

        # Phase 2: evaluate every page of every run
        for r in runs:
            if r["run_id"] not in masters:
                continue
            try:
                _test_pages(r, masters[r["run_id"]], infos[r["file_hash"]], candidates, canonical[r["run_id"]], s, tick)
            except Exception as e:
                _update(r["run_id"], status="failed", message=_error_text(e))


def _error_text(e: Exception) -> str:
    return str(e)[:300] if isinstance(e, AdobeUnavailable) else sanitize_error(e)


def _analyse_document(group: list[dict], cache: Path, tick) -> dict:
    cache.mkdir(parents=True, exist_ok=True)
    r0 = group[0]
    adobe_runs = [r for r in group if r.get("ocr_engine") == "adobe"]
    upright = UprightPdf() if adobe_runs else None
    n = r0["page_count"]
    paths = []
    for r in group:
        _update(r["run_id"], status="running", message="analysing pages")
    for i, img in enumerate(_pages(r0), start=1):
        A = analyse_page(img)
        for r in group:
            folder = run_dir(r["run_id"])
            _save_display(A["image"], folder / f"page_{i}.jpg")
            if i == r["master_page"]:
                _save_display(A["image"], folder / "master.jpg")
            _update(r["run_id"], progress=round(0.5 * i / n, 3), message=f"analysing page {i}/{n}")
        if upright is not None:
            upright.add(A["image"])
        A.pop("image", None)                         # keep memory flat on big folders
        path = cache / f"p{i}.pkl"
        path.write_bytes(pickle.dumps(A))            # our own temporary data, deleted after the batch
        paths.append(path)
        tick(f"{r0['filename']}: page {i} analysed")
    info = {"paths": paths, "adobe": None, "adobe_error": None, "scan_text": None}
    if any(r.get("ocr_engine") == "scan_text" for r in group):
        t0 = time.perf_counter()
        src = next(run_dir(r0["run_id"]).glob("source.*"))
        info["scan_text"] = text_layer.read_pages(src.read_bytes()) if src.suffix == ".pdf" else []
        info["scan_text_ms"] = (time.perf_counter() - t0) * 1000 / max(1, n)
    if upright is not None:
        for r in adobe_runs:
            _update(r["run_id"], message="sending pages to Adobe PDF Services (OCR + Extract)")
        meta = json.loads((run_dir(adobe_runs[0]["run_id"]) / "input.json").read_text())
        try:
            info["adobe"] = adobe_engine.read_document(upright, run_dir(adobe_runs[0]["run_id"]),
                                                       meta.get("language", "english"), provider=ADOBE_PROVIDER)
        except AdobeUnavailable as e:
            info["adobe_error"] = str(e)
        except Exception as e:
            info["adobe_error"] = "Adobe PDF Services failed: " + sanitize_error(e)
    return info


def _load(info: dict, page: int, engine: str) -> dict:
    A = pickle.loads(info["paths"][page - 1].read_bytes())
    if engine == "adobe":
        if info["adobe"] is None:
            raise AdobeUnavailable(info["adobe_error"] or "Adobe result missing")
        A = adobe_engine.with_engine(A, info["adobe"]["pages"][page - 1])
    elif engine == "scan_text":
        pages = info.get("scan_text") or []
        if page > len(pages):
            raise ValidationError("the document has no embedded text layer")
        A = adobe_engine.with_engine(A, text_layer.page_for_engine(pages[page - 1], A["rotation_applied"],
                                                                   info.get("scan_text_ms", 0)), "scan_text")
    return A


def _build_master(r: dict, info: dict) -> dict:
    engine = r.get("ocr_engine") or "tesseract"
    folder = run_dir(r["run_id"])
    meta = json.loads((folder / "input.json").read_text())
    A = _load(info, r["master_page"], engine)
    gt = meta.get("ground_truth")
    if not gt or not (gt.get("ground_truth_text") or "").strip():
        gt = {"ground_truth_text": A["text"], "document_name": r["document_name"], "language": meta["language"],
              "ground_truth_source": f"{engine} OCR of the master page (no verified ground truth supplied): accuracy "
                                     "is agreement with the master's own OCR, not true accuracy"}
    P = build_profile(gt, A)
    plan = test_plan(P)
    (folder / "plan.json").write_text(json.dumps({"profile": _public_profile(P), "plan": plan}, ensure_ascii=False))
    _update(r["run_id"], message="master analysed; test plan ready", progress=0.55)
    return {"profile": P, "analysis": A}


def _test_pages(r: dict, master: dict, info: dict, candidates: list, expected_id: str, s, tick) -> None:
    rid = r["run_id"]
    engine = r.get("ocr_engine") or "tesseract"
    folder = run_dir(rid)
    P = master["profile"]
    page_results = []
    for i in range(1, r["page_count"] + 1):
        t0 = time.perf_counter()
        A = master["analysis"] if i == r["master_page"] else _load(info, i, engine)
        match = match_document(f"{rid}-p{i}", [A["features"]], 1, A["text"], candidates, s.matching)
        base = 0 if engine == "scan_text" else A["analysis_ms"]     # scan_text: OCR was done by the scanner app
        ms = base + (A.get("engine_ms") or 0) + (time.perf_counter() - t0) * 1000
        ev = evaluate_page(P, A, match, expected_id, ms, s.decision["important_field_patterns"])
        m = ev["metrics"]
        dec = decide(DecisionInput(ocr_ok=True, ocr_error=None, ocr_empty=ev["ocr_empty"],
                                   match_score=match["match_score"], matched_master_id=match["best_candidate_id"],
                                   expected_master_id=expected_id, ocr_accuracy=m["character_accuracy"],
                                   important_fields_failed=m["important_fields_failed"] or [], mock_mode=False),
                     s.decision)
        page_results.append({
            "page": i, "role": "master" if i == r["master_page"] else "test", "engine": engine,
            "decision": dec.to_dict(), "status": dec.status, "counts": ev["counts"], "applicable": ev["applicable"],
            "pass_rate": ev["pass_rate"], "metrics": m, "cases": ev["cases"], "fields": ev["fields"],
            "context": {
                "rotation_applied": A["rotation_applied"], "osd": A["osd"], "detected_condition": A["quality"]["detected_condition"],
                "quality": A["quality"], "deformation": A["deformation"], "layout": A["layout"], "qr": A["qr"],
                "mean_confidence": A["mean_confidence"], "size_px": A["size_px"], "ocr_ms": A["ocr_ms"],
                "engine": engine, "engine_ms": A.get("engine_ms"), "processing_ms": round(ms),
            },
            "match": {k: match[k] for k in ("match_score", "status", "confidence_level", "best_candidate_id",
                                             "margin_to_second")} | {
                "candidates": [{"master_id": c["master_id"], "document_name": c["document_name"], "score": c["score"],
                                "signals": c["signals"]} for c in match["candidate_documents"]]},
            "ocr_text": A["text"], "diff": word_diff(P["ground_truth_text"], ev["prepared_text"]),
        })
        _update(rid, progress=round(0.55 + 0.45 * i / r["page_count"], 3), message=f"testing page {i}/{r['page_count']}")
        tick(f"{r['filename']} [{engine}]: page {i}")
    report = {"run_id": rid, "document_name": r["document_name"], "filename": r["filename"], "folder": r.get("folder"),
              "file_hash": r["file_hash"], "engine": r["engine"], "ocr_engine": engine, "master_page": r["master_page"],
              "expected_master_id": expected_id,
              "text_layer": json.loads((folder / "input.json").read_text()).get("text_layer"),
              "page_count": r["page_count"], "profile": _public_profile(P), "plan": test_plan(P),
              "pages": page_results, "created_at": r["created_at"],
              "master_features": master["analysis"]["features"].to_dict()}
    if engine == "adobe" and info.get("adobe"):
        ad = info["adobe"]
        report["adobe"] = {"text_source": ad["text_source"], "warnings": ad["warnings"],
                           "processing_ms": ad["processing_ms"], "api_steps": ad["api_status"]}
    report["summary"] = summarise(report)
    (folder / "report.json").write_text(json.dumps(report, ensure_ascii=False))
    _update(rid, status="done", progress=1.0, message="complete", summary=report["summary"])


def document_identity(r: dict) -> str:
    """Same verified ground truth -> same document (e.g. two scans of one handout); otherwise the file."""
    try:
        gt = json.loads((run_dir(r["run_id"]) / "input.json").read_text()).get("ground_truth") or {}
    except (OSError, ValueError):
        gt = {}
    name = (gt.get("document_name") or "").strip().lower()
    return f"doc:{name}" if name and (gt.get("ground_truth_text") or "").strip() else f"file:{r['file_hash']}"


def _previous_master_candidates(exclude: set[str]) -> list:
    out, seen = [], set(exclude)
    for r in list_runs():
        if r["status"] != "done":
            continue
        key = document_identity(r)
        if key in seen:
            continue
        rep = get_report(r["run_id"])
        if not rep:
            continue
        feats = rep.get("master_features")
        if feats:
            seen.add(key)
            out.append(MasterCandidate(r["run_id"], 1, [PageFeatures.from_dict(feats)], rep["profile"]["ground_truth_text"],
                                       "full_page", r["document_name"]))
    return out


def _public_profile(P: dict) -> dict:
    return {k: v for k, v in P.items() if k not in ("punctuation",)}


def summarise(report: dict) -> dict:
    pages = report["pages"]
    tests = [p for p in pages if p["role"] == "test"]
    counts = {s: sum(p["counts"][s] for p in pages) for s in ("PASS", "WARNING", "FAIL", "N/A")}
    acc = [p["metrics"]["character_accuracy"] for p in tests if p["metrics"]["character_accuracy"] is not None]
    wacc = [p["metrics"]["word_accuracy"] for p in tests if p["metrics"]["word_accuracy"] is not None]
    master = next((p for p in pages if p["role"] == "master"), None)
    return {
        "pages": len(pages), "test_pages": len(tests),
        "cases_total": sum(len(p["cases"]) for p in pages), "cases_applicable": sum(p["applicable"] for p in pages),
        "case_counts": counts,
        "page_status": {s: sum(p["status"] == s for p in pages) for s in ("PASS", "WARNING", "FAIL", "REVIEW_REQUIRED", "ERROR")},
        "avg_char_accuracy_test_pages": round(sum(acc) / len(acc), 4) if acc else None,
        "avg_word_accuracy_test_pages": round(sum(wacc) / len(wacc), 4) if wacc else None,
        "master_char_accuracy": master["metrics"]["character_accuracy"] if master else None,
        "worst_page": min(tests, key=lambda p: p["metrics"]["character_accuracy"] or 0)["page"] if tests else None,
        "matching_correct": sum(1 for p in pages if p["match"]["best_candidate_id"] ==
                                report.get("expected_master_id", report["run_id"])),
        "ocr_engine": report.get("ocr_engine", "tesseract"),
    }


# --------------------------------------------------------------------------- read

def get_run(run_id: str) -> dict | None:
    _ensure_table()
    return db.fetch_one("SELECT * FROM doc_runs WHERE run_id=?", (run_id,))


def list_runs() -> list[dict]:
    _ensure_table()
    rows = db.fetch_all("SELECT * FROM doc_runs ORDER BY created_at, rowid")
    for r in rows:
        if isinstance(r.get("summary"), str):
            r["summary"] = json.loads(r["summary"])
    return rows


def get_report(run_id: str) -> dict | None:
    p = run_dir(run_id) / "report.json"
    return json.loads(p.read_text()) if p.exists() else None


def get_plan(run_id: str) -> dict | None:
    p = run_dir(run_id) / "plan.json"
    return json.loads(p.read_text()) if p.exists() else None


def delete_run(run_id: str) -> None:
    import shutil

    shutil.rmtree(run_dir(run_id), ignore_errors=True)
    db.execute("DELETE FROM doc_runs WHERE run_id=?", (run_id,))


def dashboard() -> dict:
    runs = [r for r in list_runs()]
    docs, all_pages, contexts = [], [], []
    cat_counts = {c: {"PASS": 0, "WARNING": 0, "FAIL": 0, "N/A": 0} for c in CATEGORIES}
    case_counts = {cid: {"name": name, "category": cat, "PASS": 0, "WARNING": 0, "FAIL": 0, "N/A": 0}
                   for cid, cat, name, _ in CATALOG}
    rule_hits = {r[0]: 0 for r in DECISION_TABLE if r[0] != "--"}
    for r in runs:
        rep = get_report(r["run_id"]) if r["status"] == "done" else None
        docs.append({"run_id": r["run_id"], "document_name": r["document_name"], "filename": r["filename"],
                     "folder": r.get("folder"), "ocr_engine": r.get("ocr_engine") or "tesseract",
                     "status": r["status"], "progress": r["progress"], "message": r["message"],
                     "page_count": r["page_count"], "summary": r.get("summary")})
        if not rep:
            continue
        for p in rep["pages"]:
            rule_hits[p["decision"]["rule"]] = rule_hits.get(p["decision"]["rule"], 0) + 1
            for c in p["cases"]:
                cat_counts[c["category"]][c["status"]] += 1
                case_counts[c["id"]][c["status"]] += 1
            all_pages.append({"run_id": r["run_id"], "document_name": r["document_name"], "page": p["page"],
                              "ocr_engine": r.get("ocr_engine") or "tesseract", "file_hash": r["file_hash"],
                              "role": p["role"], "status": p["status"], "pass_rate": p["pass_rate"],
                              "char_accuracy": p["metrics"]["character_accuracy"],
                              "word_accuracy": p["metrics"]["word_accuracy"], "counts": p["counts"]})
            cx = p["context"]
            contexts.append({"run_id": r["run_id"], "document_name": r["document_name"], "page": p["page"],
                             "ocr_engine": r.get("ocr_engine") or "tesseract",
                             "role": p["role"], "detected_condition": cx["detected_condition"],
                             "rotation": cx["rotation_applied"], "skew": cx["quality"]["skew_deg"],
                             "brightness": cx["quality"]["brightness"], "contrast": cx["quality"]["contrast"],
                             "sharpness": cx["quality"]["sharpness"], "deformation": cx["deformation"],
                             "mean_confidence": cx["mean_confidence"], "columns": cx["layout"]["columns"],
                             "words": cx["layout"]["words"], "match_score": p["match"]["match_score"],
                             "processing_ms": cx["processing_ms"]})
    tot = {s: sum(v[s] for v in cat_counts.values()) for s in ("PASS", "WARNING", "FAIL", "N/A")}
    tests = [p for p in all_pages if p["role"] == "test" and p["char_accuracy"] is not None]
    return {
        "documents": docs, "pages": all_pages, "contexts": contexts,
        "totals": {"documents": len([d for d in docs if d["status"] == "done"]), "pages": len(all_pages),
                   "test_cases_run": sum(tot.values()), "applicable": sum(tot.values()) - tot["N/A"], **tot,
                   "avg_char_accuracy": round(sum(p["char_accuracy"] for p in tests) / len(tests), 4) if tests else None,
                   "avg_word_accuracy": round(sum(p["word_accuracy"] for p in tests) / len(tests), 4) if tests else None,
                   "page_status": {s: sum(p["status"] == s for p in all_pages) for s in
                                   ("PASS", "WARNING", "FAIL", "REVIEW_REQUIRED", "ERROR")}},
        "categories": cat_counts, "cases": case_counts,
        "decision_table": [{"rule": r, "condition": c, "result": o, "hits": rule_hits.get(r, 0)} for r, c, o in DECISION_TABLE],
        "catalog": [{"id": i, "category": c, "name": n, "rule": rule} for i, c, n, rule in CATALOG],
        "engine": {"tesseract": tesseract.version(), "languages": tesseract.installed_languages(),
                   "adobe": adobe_engine.adobe_status()},
        "engines": engine_summary(all_pages),
        "engine_comparison": engine_comparison(all_pages),
    }


def _avg(xs):
    xs = [x for x in xs if x is not None]
    return round(sum(xs) / len(xs), 4) if xs else None


def engine_summary(pages: list[dict]) -> dict:
    out = {}
    for eng in sorted({p["ocr_engine"] for p in pages}):
        ps = [p for p in pages if p["ocr_engine"] == eng]
        tests = [p for p in ps if p["role"] == "test"]
        out[eng] = {"pages": len(ps), "documents": len({p["run_id"] for p in ps}),
                    "avg_char_accuracy": _avg([p["char_accuracy"] for p in tests]),
                    "avg_word_accuracy": _avg([p["word_accuracy"] for p in tests]),
                    "master_char_accuracy": _avg([p["char_accuracy"] for p in ps if p["role"] == "master"]),
                    "avg_pass_rate": _avg([p["pass_rate"] for p in ps])}
    return out


def engine_comparison(pages: list[dict]) -> list[dict]:
    """Same file tested with two or more engines: per-document and per-page results side by side
    (latest run per engine; engines in the order scanner text, Tesseract, Adobe)."""
    latest: dict[tuple, str] = {}
    for p in pages:
        latest[(p["file_hash"], p["ocr_engine"])] = p["run_id"]
    out = []
    for h in dict.fromkeys(p["file_hash"] for p in pages):
        engines = [e for e in adobe_engine.ENGINES if (h, e) in latest]
        if len(engines) < 2:
            continue
        by = {e: {p["page"]: p for p in pages if p["run_id"] == latest[(h, e)]} for e in engines}
        common = sorted(set.intersection(*(set(v) for v in by.values())))
        rows = []
        for n in common:
            first = by[engines[0]][n]
            rows.append({"page": n, "role": first["role"],
                         "char": {e: by[e][n]["char_accuracy"] for e in engines},
                         "word": {e: by[e][n]["word_accuracy"] for e in engines},
                         "pass_rate": {e: by[e][n]["pass_rate"] for e in engines},
                         "status": {e: by[e][n]["status"] for e in engines}})
        tests = [r for r in rows if r["role"] == "test"]
        best = {e: 0 for e in engines}
        for r in rows:
            vals = {e: r["char"][e] or 0 for e in engines}
            top = max(vals.values())
            winners = [e for e, v in vals.items() if v >= top - 0.005]
            if len(winners) == 1:
                best[winners[0]] += 1
        out.append({"document_name": next(iter(by[engines[0]].values()))["document_name"], "engines": engines,
                    "runs": {e: latest[(h, e)] for e in engines}, "pages": rows,
                    "avg_char": {e: _avg([r["char"][e] for r in tests]) for e in engines},
                    "avg_word": {e: _avg([r["word"][e] for r in tests]) for e in engines},
                    "master_char": {e: next((r["char"][e] for r in rows if r["role"] == "master"), None) for e in engines},
                    "best_pages": best})
    return out
