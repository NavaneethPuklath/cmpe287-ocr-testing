"""FastAPI application: REST API + static dashboard.

Adobe credentials stay on the server; responses never include file-system paths or
credentials. Run with:  uvicorn src.api.app:app --port 8000
"""
from __future__ import annotations

import logging
import os
import threading
import traceback
from typing import List, Optional

from fastapi import FastAPI, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse, Response
from fastapi.staticfiles import StaticFiles

from .. import db
from ..config import adobe_credentials_present, get_settings, missing_adobe_env_vars
from ..dataset.manifest import read_manifest
from ..dataset.taxonomy import CONDITIONS, DOCUMENT_TYPES, EXTRA_CONDITIONS
from ..evaluation.diff import word_diff
from ..ocr.factory import ProviderConfigError, resolve_mode
from ..reports.coverage import compute_coverage
from ..reports.export import export_csv, export_json, export_pdf
from ..security import RateLimiter, ValidationError, redact_secrets, sanitize_error
from ..services import masters as master_svc
from ..doctest import folder as doc_folder
from ..doctest import runner as doc_runner
from ..d3 import results as d3_results
from ..services import pipeline, scans as scan_svc, workspace
from ..services.storage import abs_path, new_id
from ..testing.generator import generate_test_cases, list_test_cases
from ..testing.runner import run_test_cases

log = logging.getLogger("ocrtest")
settings = get_settings()
WEB_DIR = settings.root / "web"
MAX_GT_BYTES = 5 * 1024 * 1024
# Pages may not be embedded in frames, except by the origins listed here (space-separated), e.g. a
# Hugging Face Space page: OCRTEST_FRAME_ANCESTORS="https://huggingface.co". Default: no framing at all.
FRAME_ANCESTORS = "".join(c for c in os.environ.get("OCRTEST_FRAME_ANCESTORS", "") if c not in ";\r\n").strip() or "'none'"

app = FastAPI(title="CMPE 287 OCR Testing System", version="1.0.0")
limiter = RateLimiter(int(settings.app.get("rate_limit_per_minute", 120)))


# ----------------------------------------------------------------------------- middleware / errors

@app.middleware("http")
async def security_middleware(request: Request, call_next):
    if request.method in ("POST", "PUT", "DELETE"):
        client = request.client.host if request.client else "unknown"
        if not limiter.allow(client):
            return JSONResponse({"error": "Rate limit exceeded, try again shortly"}, status_code=429)
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    if FRAME_ANCESTORS == "'none'":
        response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
        f"object-src 'none'; frame-ancestors {FRAME_ANCESTORS}")
    return response


@app.exception_handler(ValidationError)
async def validation_handler(_request: Request, exc: ValidationError):
    return JSONResponse({"error": str(exc)}, status_code=400)


@app.exception_handler(ProviderConfigError)
async def provider_handler(_request: Request, exc: ProviderConfigError):
    return JSONResponse({"error": str(exc)}, status_code=400)


@app.exception_handler(Exception)
async def unhandled(_request: Request, exc: Exception):
    log.error("unhandled error: %s", redact_secrets("".join(traceback.format_exception(exc))))
    return JSONResponse({"error": "Internal error: " + sanitize_error(exc)}, status_code=500)


async def read_upload(upload: UploadFile, limit_mb: float) -> bytes:
    data = await upload.read(int(limit_mb * 1024 * 1024) + 1)
    if len(data) > limit_mb * 1024 * 1024:
        raise ValidationError(f"File exceeds the {limit_mb:g} MB limit")
    return data


# ----------------------------------------------------------------------------- jobs (background work)

def _job(kind: str) -> str:
    job_id = new_id("JOB")
    db.insert("jobs", {"job_id": job_id, "kind": kind, "status": "running", "progress": 0.0, "message": "",
                       "created_at": db.now_iso(), "updated_at": db.now_iso()})
    return job_id


def _job_update(job_id: str, **vals) -> None:
    db.update("jobs", "job_id", job_id, {**vals, "updated_at": db.now_iso()})


def _run_in_thread(job_id: str, fn) -> None:
    def target():
        try:
            msg = fn()
            _job_update(job_id, status="done", progress=1.0, message=str(msg)[:500])
        except Exception as e:  # noqa: BLE001
            log.error("job %s failed: %s", job_id, redact_secrets(str(e)))
            _job_update(job_id, status="failed", message=sanitize_error(e))
        finally:
            db.reset_connections()

    threading.Thread(target=target, daemon=True).start()


@app.get("/api/jobs/{job_id}")
def get_job(job_id: str):
    j = db.fetch_one("SELECT * FROM jobs WHERE job_id=?", (job_id,))
    if not j:
        raise HTTPException(404, "job not found")
    return j


# ----------------------------------------------------------------------------- health / config

@app.get("/api/health")
def health():
    try:
        mode = resolve_mode(settings)
    except ProviderConfigError as e:
        mode = f"misconfigured: {e}"
    return {"status": "ok",
            "ocr_mode": {"adobe": "ADOBE", "mock": "MOCK_MODE", "tesseract": "TESSERACT"}.get(mode, mode),
            "tesseract": doc_runner.tesseract.version(),
            "adobe_configured": adobe_credentials_present(), "missing_env_vars": missing_adobe_env_vars(),
            "thresholds": {"matching": {k: v for k, v in settings.matching.items()},
                           "decision": {k: v for k, v in settings.decision.items()}},
            "document_types": DOCUMENT_TYPES, "conditions": {**CONDITIONS, **EXTRA_CONDITIONS}}


# ----------------------------------------------------------------------------- dataset

@app.get("/api/dataset/status")
def dataset_status():
    man = settings.data_dir / "manifest.csv"
    rows = read_manifest(man) if man.exists() else []
    return {
        "manifest_present": man.exists(),
        "dataset": "Gritworks/docling-degraded-scan-bench",
        "master_documents_prepared": sum(r["condition"] == "clean" and r["split"] != "holdout" for r in rows),
        "scanned_documents_prepared": sum(r["condition"] != "clean" for r in rows),
        "masters_registered": db.fetch_one("SELECT COUNT(*) n FROM masters")["n"],
        "test_cases": db.fetch_one("SELECT COUNT(*) n FROM test_cases")["n"],
        "conditions_available": sorted({r["condition"] for r in rows}),
        "document_types_available": sorted({r["document_type"] for r in rows if r["document_type"]}),
        "languages_available": sorted({r["language"] for r in rows if r["language"]}),
        "splits": {s: sum(r["split"] == s for r in rows) for s in sorted({r["split"] for r in rows})},
    }


@app.post("/api/dataset/download")
def dataset_download(max_pages: int = Form(8), include_synthetic: bool = Form(True)):
    if not 1 <= max_pages <= 37:
        raise ValidationError("max_pages must be between 1 and 37")
    job_id = _job("dataset_download")

    def work():
        import sys

        sys.path.insert(0, str(settings.root / "scripts"))
        import augment_dataset
        import download_dataset
        import generate_synthetic_masters

        _job_update(job_id, message="downloading", progress=0.1)
        download_dataset.main(["--max-pages", str(max_pages), "--extract"])
        if include_synthetic:
            _job_update(job_id, message="rendering synthetic masters", progress=0.5)
            generate_synthetic_masters.main([])
        _job_update(job_id, message="augmenting", progress=0.6)
        augment_dataset.main(["--no-previews"])
        scan_svc.known_file_index.cache_clear()
        _job_update(job_id, message="registering masters", progress=0.85)
        reg = master_svc.register_all_prepared()
        cases = generate_test_cases()
        return f"registered {reg['registered']} masters, {len(cases)} test cases"

    _run_in_thread(job_id, work)
    return {"job_id": job_id}


@app.post("/api/dataset/register")
def dataset_register():
    reg = master_svc.register_all_prepared()
    cases = generate_test_cases()
    return {**reg, "test_cases": len(cases)}


# ----------------------------------------------------------------------------- masters

@app.get("/api/masters")
def masters_list():
    return master_svc.list_masters()


@app.post("/api/masters")
async def masters_upload(file: UploadFile = File(...), document_name: str = Form(...), document_type: str = Form(...),
                         language: str = Form("english"), ground_truth_text: Optional[str] = Form(None),
                         ground_truth_file: Optional[UploadFile] = File(None), master_id: Optional[str] = Form(None)):
    data = await read_upload(file, settings.app["max_upload_mb"])
    gt = None
    if ground_truth_file is not None and ground_truth_file.filename:
        gt = master_svc.parse_ground_truth_file(ground_truth_file.filename,
                                                await read_upload(ground_truth_file, MAX_GT_BYTES / 1024 / 1024))
    elif ground_truth_text:
        if len(ground_truth_text) > 500_000:
            raise ValidationError("ground_truth_text is too long")
        gt = {"ground_truth_text": ground_truth_text, "fields": [], "gt_coverage": "full_page"}
    m = master_svc.register_master(file_bytes=data, filename=file.filename or "upload", document_name=document_name,
                                   document_type=document_type, language=language, ground_truth=gt,
                                   master_id=master_id or None)
    return master_svc.public_master(m)


@app.get("/api/masters/{master_id}")
def masters_get(master_id: str):
    m = master_svc.get_master(master_id)
    if not m:
        raise HTTPException(404, "master not found")
    return master_svc.public_master(m)


@app.get("/api/masters/{master_id}/scans")
def masters_scans(master_id: str):
    return scan_svc.scans_for_master(master_id)


@app.get("/api/masters/{master_id}/image")
def masters_image(master_id: str):
    p = master_svc.master_image_path(master_id)
    if not p or not p.exists():
        raise HTTPException(404, "image not found")
    return FileResponse(p, media_type="image/png")


# ----------------------------------------------------------------------------- scans & testing

@app.post("/api/scans")
async def scans_upload(file: UploadFile = File(...), language: str = Form("english"),
                       source_condition: Optional[str] = Form(None)):
    data = await read_upload(file, settings.app["max_upload_mb"])
    sc = scan_svc.upload_scan(file_bytes=data, filename=file.filename or "scan", language=language,
                              source_condition=source_condition or None)
    return scan_svc.public_scan(sc)


@app.post("/api/scans/{scan_id}/test")
def scans_test(scan_id: str, expected_master_id: Optional[str] = Form(None), provider: Optional[str] = Form(None)):
    if not scan_svc.get_scan(scan_id):
        raise HTTPException(404, "scan not found")
    if expected_master_id and not master_svc.get_master(expected_master_id):
        raise ValidationError("expected_master_id is not a registered master")
    if provider and provider not in ("auto", "mock", "adobe", "tesseract"):
        raise ValidationError("provider must be auto, mock, adobe or tesseract")
    return pipeline.run_scan_test(scan_id, expected_master_id=expected_master_id or None, provider=provider)


@app.post("/api/test/upload-and-run")
async def upload_and_run(file: UploadFile = File(...), language: str = Form("english"),
                         source_condition: Optional[str] = Form(None), expected_master_id: Optional[str] = Form(None),
                         provider: Optional[str] = Form(None)):
    data = await read_upload(file, settings.app["max_upload_mb"])
    sc = scan_svc.upload_scan(file_bytes=data, filename=file.filename or "scan", language=language,
                              source_condition=source_condition or None)
    return scans_test(sc["scan_id"], expected_master_id, provider)


@app.get("/api/scans/{scan_id}/image")
def scans_image(scan_id: str):
    sc = scan_svc.get_scan(scan_id)
    p = abs_path(sc["page_image_path"]) if sc else None
    if not p or not p.exists():
        raise HTTPException(404, "image not found")
    return FileResponse(p, media_type="image/png")


# ----------------------------------------------------------------------------- results

@app.get("/api/results")
def results_list(limit: int = Query(200, ge=1, le=2000)):
    return pipeline.list_results(limit)


@app.get("/api/results/{result_id}")
def results_get(result_id: str):
    r = pipeline.get_result(result_id)
    if not r:
        raise HTTPException(404, "result not found")
    metrics = r.get("metrics_json") or {}
    return {"summary": metrics.get("summary"), "match": r.get("match_json"), "decision": r.get("decision_json"),
            "ocr": r.get("ocr_json"), "fields": metrics.get("fields", [])}


@app.get("/api/results/{result_id}/comparison")
def results_comparison(result_id: str):
    r = pipeline.get_result(result_id)
    if not r:
        raise HTTPException(404, "result not found")
    summary = (r.get("metrics_json") or {}).get("summary", {})
    master_id = summary.get("master_id")
    master = master_svc.get_master(master_id) if master_id else None
    gt = (master or {}).get("ground_truth_text", "")
    ocr_text = r.get("ocr_text_raw") or ""
    return {
        "result_id": result_id, "scan_id": r["scan_id"], "master_id": master_id,
        "master_image": f"/api/masters/{master_id}/image" if master else None,
        "scan_image": f"/api/scans/{r['scan_id']}/image",
        "ground_truth_text": gt, "ocr_text": ocr_text,
        "ocr_text_normalized": r.get("ocr_text_normalized") or "",
        "gt_coverage": (master or {}).get("gt_coverage"),
        "ocr_mode": r.get("ocr_mode"), "diff": word_diff(gt, ocr_text),
        "fields": (r.get("metrics_json") or {}).get("fields", []), "summary": summary,
    }


# ----------------------------------------------------------------------------- test cases

@app.post("/api/testcases/generate")
def testcases_generate():
    master_svc.register_all_prepared()
    cases = generate_test_cases()
    return {"generated": len(cases)}


@app.get("/api/testcases")
def testcases_list(document_type: Optional[str] = None, condition: Optional[str] = None,
                   category: Optional[str] = None, status: Optional[str] = None):
    return list_test_cases(document_type=document_type, condition=condition, category=category, status=status)


@app.post("/api/testcases/run")
def testcases_run(limit: Optional[int] = Form(None), condition: Optional[str] = Form(None),
                  document_type: Optional[str] = Form(None), category: Optional[str] = Form(None),
                  provider: Optional[str] = Form(None), only_not_run: bool = Form(False)):
    resolve_mode(settings, provider)    # fail fast if adobe requested without credentials
    job_id = _job("test_run")

    def work():
        def progress(i, n, _r):
            _job_update(job_id, progress=i / n, message=f"{i}/{n} test cases")

        out = run_test_cases(limit=limit, provider=provider, only_not_run=only_not_run, progress=progress,
                             condition=condition or None, document_type=document_type or None,
                             category=category or None)
        return f"executed {len(out)} test cases"

    _run_in_thread(job_id, work)
    return {"job_id": job_id}


# ----------------------------------------------------------------------------- coverage & reports

@app.get("/api/coverage")
def coverage():
    return compute_coverage()


@app.get("/api/reports/export")
def reports_export(format: str = Query("csv", pattern="^(csv|json|pdf)$")):
    if format == "csv":
        return PlainTextResponse(export_csv(), media_type="text/csv",
                                 headers={"Content-Disposition": "attachment; filename=ocr_test_report.csv"})
    if format == "json":
        return Response(export_json(), media_type="application/json",
                        headers={"Content-Disposition": "attachment; filename=ocr_test_report.json"})
    return Response(export_pdf(), media_type="application/pdf",
                    headers={"Content-Disposition": "attachment; filename=ocr_test_report.pdf"})


# ----------------------------------------------------------------------------- upload & compare workspace

@app.post("/api/workspace/upload")
async def workspace_upload(role: str = Form(...), files: List[UploadFile] = File(...),
                           document_name: Optional[str] = Form(None), document_type: str = Form("form"),
                           language: str = Form("english"), ground_truth_text: Optional[str] = Form(None),
                           ground_truth_file: Optional[UploadFile] = File(None),
                           derive_gt_with_ocr: bool = Form(False), source_condition: Optional[str] = Form(None),
                           expected_master_id: Optional[str] = Form(None)):
    if role not in workspace.ROLES:
        raise ValidationError("role must be 'master' or 'test'")
    if not files or len(files) > 50:
        raise ValidationError("Upload between 1 and 50 files at a time")
    gt = None
    if role == "master":
        if ground_truth_file is not None and ground_truth_file.filename:
            gt = master_svc.parse_ground_truth_file(ground_truth_file.filename,
                                                    await read_upload(ground_truth_file, MAX_GT_BYTES / 1024 / 1024))
        elif ground_truth_text and ground_truth_text.strip():
            if len(ground_truth_text) > 500_000:
                raise ValidationError("ground_truth_text is too long")
            gt = {"ground_truth_text": ground_truth_text, "fields": [], "gt_coverage": "full_page"}
        if gt and len(files) > 1:
            raise ValidationError("Ground truth can only be attached when uploading a single master document")
    created, errors = [], []
    for f in files:
        try:
            data = await read_upload(f, settings.app["max_upload_mb"])
            if role == "master":
                created.append(workspace.add_master(
                    file_bytes=data, filename=f.filename or "master", document_name=document_name if len(files) == 1
                    else None, document_type=document_type, language=language, ground_truth=gt,
                    derive_gt_with_ocr=derive_gt_with_ocr))
            else:
                created.append(workspace.add_test(
                    file_bytes=data, filename=f.filename or "scan", language=language,
                    source_condition=source_condition or None, expected_master_id=expected_master_id or None))
        except ValidationError as e:
            errors.append({"filename": f.filename, "error": str(e)})
    return {"created": created, "errors": errors}


@app.get("/api/workspace")
def workspace_list():
    return workspace.list_workspace()


@app.delete("/api/workspace/{item_id}")
def workspace_remove(item_id: str):
    try:
        workspace.remove_item(item_id)
    except KeyError:
        raise HTTPException(404, "item not found")
    return {"removed": item_id}


@app.post("/api/workspace/compare")
def workspace_compare(provider: Optional[str] = Form(None), recompare: bool = Form(False),
                      scope: str = Form("all")):
    if provider and provider not in ("auto", "mock", "adobe", "tesseract"):
        raise ValidationError("provider must be auto, mock, adobe or tesseract")
    resolve_mode(settings, provider)
    if scope not in ("all", "workspace"):
        raise ValidationError("scope must be 'all' or 'workspace'")
    pending = [t for t in workspace.list_workspace()["tests"] if recompare or not t["compared"]]
    if not pending:
        raise ValidationError("No test documents to compare. Upload test documents first "
                              "(or tick 're-compare' to run them again).")
    job_id = _job("compare_all")

    def work():
        def progress(i, n, _r):
            _job_update(job_id, progress=i / n, message=f"compared {i}/{n} test documents")

        out = workspace.compare_all(provider=provider, recompare=recompare, scope=scope, progress=progress)
        return f"compared {len(out)} test documents"

    _run_in_thread(job_id, work)
    return {"job_id": job_id, "pending": len(pending)}


@app.get("/api/results/{result_id}/details")
def results_details(result_id: str):
    try:
        return workspace.result_details(result_id)
    except KeyError:
        raise HTTPException(404, "result not found")


# ----------------------------------------------------------------------------- multi-page document tests

@app.post("/api/doctests/inspect")
async def doctests_inspect(file: UploadFile = File(...)):
    """Step 1 of the one-document flow: count the pages and return small thumbnails so the user can
    pick the master page. Nothing is stored; the browser sends the same file again to run the tests."""
    data = await read_upload(file, max(settings.app["max_upload_mb"], 60))
    return doc_runner.inspect_document(file.filename or "document.pdf", data)


@app.post("/api/doctests")
async def doctests_create(files: List[UploadFile] = File(...), master_page: int = Form(1),
                          language: str = Form("english"), ground_truth_text: Optional[str] = Form(None),
                          ground_truth_file: Optional[UploadFile] = File(None),
                          paths: Optional[List[str]] = Form(None), images: str = Form("group"),
                          engine: str = Form("tesseract")):
    """Files, or a whole folder: the browser sends every file plus its relative path (``paths``).
    Folder mode groups loose images per sub-folder and skips unsupported/damaged files instead of failing."""
    folder_mode = bool(paths)
    limit = doc_folder.MAX_FOLDER_FILES if folder_mode else 10
    if not files or len(files) > limit:
        raise ValidationError(f"Upload between 1 and {limit} files at a time")
    if folder_mode and len(paths) != len(files):
        raise ValidationError("paths must list one relative path per file")
    if images not in ("group", "separate"):
        raise ValidationError("images must be 'group' or 'separate'")
    if not 1 <= master_page <= 200:
        raise ValidationError("master_page must be between 1 and 200")
    gt = None
    if ground_truth_file is not None and ground_truth_file.filename:
        gt = master_svc.parse_ground_truth_file(ground_truth_file.filename,
                                                await read_upload(ground_truth_file, MAX_GT_BYTES / 1024 / 1024))
    elif ground_truth_text and ground_truth_text.strip():
        gt = {"ground_truth_text": ground_truth_text}
    payload = [(f.filename or "document.pdf", await read_upload(f, max(settings.app["max_upload_mb"], 60)))
               for f in files]
    skipped = None
    if folder_mode:
        plan = doc_folder.plan_documents([(p, data) for p, (_n, data) in zip(paths, payload)],
                                         settings.app["allowed_extensions"], images)
        skipped = plan.skipped
        if gt is not None and len(plan.documents) != 1:
            raise ValidationError("Ground truth can only be supplied with a single document")
        payload = plan.documents
        if not payload:
            raise ValidationError("The folder has no supported documents (PDF, PNG, JPG, TIFF)")
    notes: list = []
    run_ids = doc_runner.create_runs(payload, master_page, language, gt, skipped=skipped, engine=engine, notes=notes)
    if not run_ids:
        raise ValidationError("None of the files could be tested: " +
                              "; ".join(f"{x['path']}: {x['reason']}" for x in (skipped or [])[:5]))
    job_id = _job("document_tests")

    def work():
        doc_runner.process_runs(run_ids, progress=lambda frac, msg: _job_update(job_id, progress=frac, message=msg))
        return f"tested {len(run_ids)} document(s)"

    _run_in_thread(job_id, work)
    return {"job_id": job_id, "run_ids": run_ids, "skipped": skipped or [], "notes": notes}


@app.get("/api/doctests/engines")
def doctests_engines():
    """Which OCR engines the document tests can use (never returns credential values)."""
    from ..doctest.adobe_engine import adobe_status

    return {"tesseract": {"available": doc_runner.tesseract.available(), "version": doc_runner.tesseract.version()},
            "scan_text": {"available": True},
            "adobe": adobe_status()}


@app.get("/api/doctests")
def doctests_list():
    return doc_runner.list_runs()


@app.get("/api/doctests/dashboard")
def doctests_dashboard():
    return doc_runner.dashboard()


@app.get("/api/doctests/{run_id}")
def doctests_get(run_id: str):
    run = doc_runner.get_run(run_id)
    if not run:
        raise HTTPException(404, "run not found")
    report = doc_runner.get_report(run_id)
    if report:
        report.pop("master_features", None)
        return {"run": run, "report": report}
    return {"run": run, "plan": doc_runner.get_plan(run_id)}


@app.get("/api/doctests/{run_id}/plan")
def doctests_plan(run_id: str):
    plan = doc_runner.get_plan(run_id)
    if not plan:
        raise HTTPException(404, "plan not ready")
    return plan


@app.get("/api/doctests/{run_id}/pages/{page}/image")
def doctests_page_image(run_id: str, page: str):
    if not doc_runner.get_run(run_id):
        raise HTTPException(404, "run not found")
    name = "master.jpg" if page == "master" else f"page_{int(page)}.jpg" if page.isdigit() else None
    p = doc_runner.run_dir(run_id) / name if name else None
    if not p or not p.exists():
        raise HTTPException(404, "image not found")
    return FileResponse(p, media_type="image/jpeg")


@app.delete("/api/doctests/{run_id}")
def doctests_delete(run_id: str):
    if not doc_runner.get_run(run_id):
        raise HTTPException(404, "run not found")
    doc_runner.delete_run(run_id)
    return {"deleted": run_id}


# ----------------------------------------------------------------------------- Deliverable 3: Adobe Scan (Android)

@app.get("/api/d3")
def d3_overview():
    return d3_results.overview()


@app.get("/api/d3/{suite}")
def d3_suite(suite: str):
    if suite not in d3_results.SUITES:
        raise HTTPException(404, "unknown suite")
    return d3_results.suite(suite)


@app.get("/api/d3/{suite}/cases/{test_id}/image")
def d3_image(suite: str, test_id: str):
    if suite not in d3_results.SUITES:
        raise HTTPException(404, "unknown suite")
    found = d3_results.image_path(suite, test_id)
    if not found:
        raise HTTPException(404, "image not found")
    return FileResponse(found[0], media_type=found[1])


@app.get("/api/d3/{suite}/cases/{test_id}/text")
def d3_text(suite: str, test_id: str):
    if suite not in d3_results.SUITES:
        raise HTTPException(404, "unknown suite")
    t = d3_results.texts(suite, test_id)
    if not t:
        raise HTTPException(404, "test case not found")
    if t["ocr_text"] is not None and t["ground_truth"]:
        t["diff"] = word_diff(t["ground_truth"], t["ocr_text"])
    return t


# ----------------------------------------------------------------------------- static dashboard

@app.get("/")
def index():
    return FileResponse(WEB_DIR / "index.html")


app.mount("/static", StaticFiles(directory=WEB_DIR), name="static")
