"""Deliverable 3: results of the Adobe Scan (Android emulator) test automation.

The automation lives in a separate folder (``[d3] dir`` in settings.toml, or ``OCRTEST_D3_DIR``),
with one sub-folder per suite:

    <d3 dir>/test_cases.csv, results/results.csv, results/summary.txt ...            (websites suite)
    <d3 dir>/documents/test_cases.csv, documents/results/results.csv ...            (documents suite)

This module only reads those files. Responses carry test ids and relative names, never
file-system paths; images and OCR text are served by test id.
"""
from __future__ import annotations

import csv
import os
import time
from collections import defaultdict
from pathlib import Path

from ..config import get_settings

SUITES = {"websites": "", "documents": "documents"}
SUITE_TITLES = {"websites": "Websites (screenshots)", "documents": "Documents (real paper captures)"}
AUG_ORDER = ["none", "blur", "dark", "rotate", "jpeg", "noise"]
NUMERIC = {"overall_ca", "target_ca", "exact_total", "exact_ok", "exact_spacing", "exact_wrong", "junk_tokens",
           "invented_tokens", "ca_percent"}
IMAGE_TYPES = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg"}


def base_dir() -> Path:
    s = get_settings()
    value = os.environ.get("OCRTEST_D3_DIR") or s.section("d3").get("dir", "../Group7_D3")
    p = Path(value).expanduser()
    return p if p.is_absolute() else (s.root / p).resolve()


def suite_dir(suite: str) -> Path:
    if suite not in SUITES:
        raise KeyError(suite)
    return base_dir() / SUITES[suite]


def _read_csv(p: Path) -> list[dict]:
    if not p.exists():
        return []
    with p.open(newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def _num(row: dict) -> dict:
    out = {}
    for k, v in row.items():
        if k in NUMERIC and v not in ("", None):
            try:
                out[k] = float(v)
            except ValueError:
                out[k] = v
        else:
            out[k] = v
    return out


def _leaves(v: str) -> list[str]:
    return [x.strip() for x in (v or "").split(";") if x.strip()]


def _run_status(d: Path, total: int) -> dict:
    """Is the automation running right now? (log written in the last 3 minutes)"""
    log = d / "results" / "run_log.txt"
    if not log.exists():
        return {"running": False}
    age = time.time() - log.stat().st_mtime
    lines = [l for l in log.read_text(errors="replace").splitlines() if l.strip()]
    progress = next((l for l in reversed(lines) if l.startswith("[")), "")
    done = sum(1 for l in lines if l.strip().startswith("ok,"))
    failed = sum(1 for l in lines if "FAILED" in l)
    todo = next((int(l.split()[0]) for l in lines if l.endswith("image(s) to scan")), None)
    finished = any(l.startswith("Test cases scored:") for l in lines)
    return {"running": age < 180 and not finished, "last_update_s": round(age), "current": progress,
            "scanned": done, "failed": failed, "to_scan": todo, "finished": finished}


def _group(rows: list[dict], key) -> dict:
    g: dict = defaultdict(lambda: {"cases": 0, "pass": 0, "ca_sum": 0.0, "exact_ok": 0, "exact_total": 0})
    for r in rows:
        keys = key(r)
        for k in keys if isinstance(keys, list) else [keys]:
            x = g[k]
            x["cases"] += 1
            x["pass"] += r.get("result") == "Pass"
            x["ca_sum"] += float(r.get("target_ca") or 0)
            x["exact_ok"] += int(r.get("exact_ok") or 0)
            x["exact_total"] += int(r.get("exact_total") or 0)
    return {k: {"cases": v["cases"], "pass": v["pass"], "pass_rate": v["pass"] / v["cases"],
                "mean_ca": v["ca_sum"] / v["cases"] / 100,
                "exact_rate": (v["exact_ok"] / v["exact_total"]) if v["exact_total"] else None}
            for k, v in g.items()}


def overview() -> dict:
    out = {"available": base_dir().exists(), "folder": base_dir().name, "suites": {}}
    for s in SUITES:
        d = suite_dir(s)
        cases = _read_csv(d / "test_cases.csv")
        res = _read_csv(d / "results" / "results.csv")
        out["suites"][s] = {"title": SUITE_TITLES[s], "cases": len(cases), "scored": len(res),
                            "pass": sum(r.get("result") == "Pass" for r in res),
                            "status": _run_status(d, len(cases))}
    return out


def suite(name: str) -> dict:
    d = suite_dir(name)
    cases = _read_csv(d / "test_cases.csv")
    results = [_num(r) for r in _read_csv(d / "results" / "results.csv")]
    by_id = {r["test_id"]: r for r in results}
    case_rows = []
    for c in cases:
        r = by_id.get(c["test_id"])
        case_rows.append({
            "test_id": c["test_id"], "base_case": c.get("base_test_case", ""), "document": c.get("document", ""),
            "augmentation": c.get("augmentation", "none"), "augmentation_model": c.get("augmentation_models", ""),
            "image": Path(c.get("image", "")).name, "input_leaves": _leaves(c.get("input_leaves", "")),
            "context_leaves": _leaves(c.get("context_leaves", "")), "feature": c.get("feature_checked", ""),
            "rule": c.get("decision_rule", ""), "expected": c.get("expected", ""),
            "previous_result": c.get("result_recorded_run", ""), "scored": r is not None,
        })
    summary_p = d / "results" / "summary.txt"
    summary_text = summary_p.read_text(errors="replace") if summary_p.exists() else ""
    coverage = [l for l in summary_text.splitlines()
                if l.startswith(("3D model", "Test cases automated", "Input leaves", "Context leaves", "   not covered",
                                 "Output sections", "Decision table rules"))]
    ctx_of = {c["test_id"]: c["context_leaves"] for c in case_rows}
    sev = {k: sum(r.get("severity") == k for r in results) for k in ("High", "Medium", "Low")}
    n = len(results)
    exact_ok = sum(int(r.get("exact_ok") or 0) for r in results)
    exact_total = sum(int(r.get("exact_total") or 0) for r in results)
    agg = {
        "by_augmentation": dict(sorted(_group(results, lambda r: r.get("augmentation") or "none").items(),
                                       key=lambda kv: AUG_ORDER.index(kv[0]) if kv[0] in AUG_ORDER else 99)),
        "by_base_case": _group(results, lambda r: r.get("base_case", "")),
        "by_rule": _group(results, lambda r: r.get("rule", "")),
        "by_context_leaf": _group(results, lambda r: ctx_of.get(r["test_id"], [])),
    }
    engine_line = next((l for l in summary_text.splitlines() if l.startswith("OCR engine:")), "")
    engines = sorted({r.get("ocr_engine") or "Adobe Scan (Android)" for r in results})
    return {
        "suite": name, "title": SUITE_TITLES[name], "status": _run_status(d, len(cases)),
        "engine": ", ".join(engines) if results else "", "engine_detail": engine_line.replace("OCR engine:", "").strip(),
        "totals": {"cases": len(cases), "scored": n, "pass": sum(r.get("result") == "Pass" for r in results),
                   "fail": sum(r.get("result") == "Fail" for r in results), "severity": sev,
                   "mean_ca": (sum(float(r.get("target_ca") or 0) for r in results) / n / 100) if n else None,
                   "exact_ok": exact_ok, "exact_total": exact_total,
                   "changed_vs_previous": [r["test_id"] for r in results if r.get("changed_vs_previous")]},
        "aggregates": agg, "coverage": coverage, "summary_text": summary_text,
        "cases": case_rows, "results": results,
    }


def _case(name: str, test_id: str) -> dict | None:
    return next((c for c in _read_csv(suite_dir(name) / "test_cases.csv") if c["test_id"] == test_id), None)


def image_path(name: str, test_id: str) -> tuple[Path, str] | None:
    c = _case(name, test_id)
    if not c:
        return None
    root = suite_dir(name).resolve()
    p = (root / c["image"]).resolve()
    if root not in p.parents or p.suffix.lower() not in IMAGE_TYPES or not p.is_file():
        return None
    return p, IMAGE_TYPES[p.suffix.lower()]


def texts(name: str, test_id: str) -> dict | None:
    c = _case(name, test_id)
    if not c:
        return None
    root = suite_dir(name).resolve()
    stem = Path(c["image"]).stem
    # text of the engine that produced the current results (Adobe Scan on the emulator, or local Tesseract)
    row = next((r for r in _read_csv(root / "results" / "results.csv") if r["test_id"] == test_id), {})
    engine = "tesseract" if row.get("ocr_engine", "").lower().startswith("tesseract") else "adobe"
    ocr_p = root / "scans_text" / f"{stem}_{engine}.txt"
    gt_p = (root / c["ground_truth"]).resolve()
    gt = gt_p.read_text(errors="replace") if root in gt_p.parents and gt_p.is_file() else ""
    return {"test_id": test_id, "ocr_text": ocr_p.read_text(errors="replace") if ocr_p.is_file() else None,
            "ground_truth": gt, "has_pdf": (root / "scans_pdf" / f"{stem}_adobe.pdf").is_file()}
