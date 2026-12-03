#!/usr/bin/env python3
"""Run the per-page OCR test suite on multi-page PDFs (page 1 = master by default).

  python scripts/run_document_tests.py ~/Downloads/scan1_test.pdf ~/Downloads/scan_2.pdf ~/Downloads/scan_3.pdf
  python scripts/run_document_tests.py doc.pdf --master-page 2 --ground-truth gt.txt
  python scripts/run_document_tests.py ~/Downloads/scans/            # a whole folder (sub-folders too)
  python scripts/run_document_tests.py ~/scans --images separate --dry-run
  python scripts/run_document_tests.py ~/scans --engine scan_text,tesseract   # Adobe Scan's own OCR vs Tesseract
  python scripts/run_document_tests.py ~/scans --engine all           # scanner text, Tesseract and Adobe API

Folders: every PDF / multi-page TIFF is one document; loose images in the same sub-folder are
combined into one document (natural filename order, first image = master) unless --images separate.
Unsupported or damaged files are listed and skipped.
"""
import argparse
import json
from pathlib import Path

import _bootstrap  # noqa: F401

from src.config import get_settings
from src.doctest.folder import FolderDocument, plan_local_folder
from src.doctest.runner import create_runs, get_report, process_runs
from src.security import ValidationError
from src.services.masters import parse_ground_truth_file


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("paths", nargs="+", type=Path, help="PDF/image files and/or folders")
    ap.add_argument("--images", choices=["group", "separate"], default="group",
                    help="folders: combine loose images per sub-folder into one document (default) or test each alone")
    ap.add_argument("--no-recursive", action="store_true", help="folders: do not descend into sub-folders")
    ap.add_argument("--dry-run", action="store_true", help="list the documents that would be tested and stop")
    ap.add_argument("--engine", default="tesseract",
                    help="scan_text (the scanner app's embedded OCR, e.g. Adobe Scan), tesseract, adobe, "
                         "or a comma list / 'both' (tesseract,adobe) / 'all'; adobe needs keys in .env")
    ap.add_argument("--master-page", type=int, default=1)
    ap.add_argument("--language", default="english")
    ap.add_argument("--ground-truth", type=Path, help=".txt or .json ground truth for the master page (single file)")
    args = ap.parse_args(argv)
    gt = None
    if args.ground_truth:
        gt = parse_ground_truth_file(args.ground_truth.name, args.ground_truth.read_bytes())
    allowed = get_settings().app["allowed_extensions"]
    docs, skipped = [], []
    for p in args.paths:
        if p.expanduser().is_dir():
            plan = plan_local_folder(p, allowed, args.images, recursive=not args.no_recursive)
            prefix = p.expanduser().resolve().name
            for d in plan.documents:
                d.name, d.folder = f"{prefix}/{d.name}", f"{prefix}/{d.folder}".rstrip("/")
            docs += plan.documents
            skipped += [{"path": f"{prefix}/{x['path']}", "reason": x["reason"]} for x in plan.skipped]
        elif p.expanduser().is_file():
            f = p.expanduser()
            docs.append(FolderDocument(f.name, "", f.name, f.read_bytes(), [f.name]))
        else:
            skipped.append({"path": str(p), "reason": "not found"})
    if args.ground_truth and len(docs) > 1:
        ap.error("--ground-truth needs exactly one document")
    print(f"{len(docs)} document(s) to test:")
    for d in docs:
        print(f"  - {d.name}" + (f"  [{len(d.sources)} images]" if len(d.sources) > 1 else ""))
    notes: list = []
    try:
        ids = create_runs(docs, args.master_page, args.language, gt, skipped=skipped, engine=args.engine,
                          notes=notes) \
            if docs and not args.dry_run else []
    except ValidationError as e:
        print(f"error: {e}")
        return 2
    for x in notes:
        print(f"note: {x['path']}: {x['reason']}")
    if skipped:
        print(f"skipped {len(skipped)} file(s):")
        for x in skipped:
            print(f"  - {x['path']}: {x['reason']}")
    if args.dry_run or not ids:
        return 0 if args.dry_run or docs else 1
    process_runs(ids, progress=lambda frac, msg: print(f"  [{frac:5.0%}] {msg}"))
    for rid in ids:
        rep = get_report(rid)
        if not rep:
            from src.doctest.runner import get_run
            run = get_run(rid)
            print(f"\n{run['filename']} [{run.get('ocr_engine')}] run {rid}: FAILED - {run['message']}")
            continue
        s = rep["summary"]
        print(f"\n{rep['document_name']} ({rep['filename']}) [{rep.get('ocr_engine', 'tesseract')}] run {rid}")
        print(f"  pages {s['pages']}  test cases {s['cases_total']} (applicable {s['cases_applicable']})  "
              f"cases {s['case_counts']}")
        print(f"  master char accuracy {s['master_char_accuracy']}  avg test-page char accuracy {s['avg_char_accuracy_test_pages']}")
        for p in rep["pages"]:
            m = p["metrics"]
            print(f"   p{p['page']:<2} {p['role']:6s} {p['status']:15s} char {m['character_accuracy']:.3f} word {m['word_accuracy']:.3f} "
                  f"pass {p['counts']['PASS']:2d} warn {p['counts']['WARNING']:2d} fail {p['counts']['FAIL']:2d} n/a {p['counts']['N/A']:2d} "
                  f"rot {p['context']['rotation_applied']:3d} cond {p['context']['detected_condition']}")
    from src.doctest.runner import dashboard
    cmp = [c for c in dashboard()["engine_comparison"] if set(c["runs"].values()) & set(ids)]
    if cmp:
        print("\nEngine comparison (avg character accuracy on test pages; master page in brackets):")
    for c in cmp:
        print(f"  {c['document_name']}: " + "  ".join(
            f"{e} {c['avg_char'][e]} [{c['master_char'][e]}] best on {c['best_pages'][e]} page(s)" for e in c["engines"]))
    print(json.dumps({"runs": ids, "skipped": skipped}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
