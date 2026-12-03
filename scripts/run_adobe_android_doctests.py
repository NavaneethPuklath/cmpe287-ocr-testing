#!/usr/bin/env python3
"""Run the 46-check document test plan on Adobe Scan (Android) output.

The D3 automation (Group7_D3/run_tests.py --suite documents) sends every real capture of the three
documents through Adobe Scan on the Android emulator and keeps each OCR'd one-page PDF. This script
joins them back into one PDF per document (same page order as the original scan, so page 1 stays the
master) and runs it with the ``scan_text`` engine, i.e. the text layer Adobe Scan embedded. The
verified ground-truth profile of each document is passed explicitly, because the joined PDF has a new
file hash. Results appear on the Dashboard and the Document tests tab next to the Tesseract runs.

  python scripts/run_adobe_android_doctests.py
  python scripts/run_adobe_android_doctests.py --d3-dir ../Group7_D3 --only TC-DM
"""
import argparse
import csv
import json
from pathlib import Path

import _bootstrap  # noqa: F401
import pymupdf

from src.config import get_settings
from src.d3.results import base_dir
from src.doctest.folder import FolderDocument
from src.doctest.runner import create_runs, get_report, process_runs

PROFILES = {"TC-DH": "hp_edge_ai_sjsuhack.json", "TC-DB": "hbr_executive_flyer.json",
            "TC-DM": "moral_tensors_decisionproofs.json"}
NAMES = {"TC-DH": "scan1_test", "TC-DB": "scan_2", "TC-DM": "scan_3"}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--d3-dir", type=Path, help="D3 automation folder (default: [d3] dir in settings.toml)")
    ap.add_argument("--only", help="comma list of base cases: TC-DH, TC-DB, TC-DM")
    args = ap.parse_args(argv)
    suite = (args.d3_dir.expanduser().resolve() if args.d3_dir else base_dir()) / "documents"
    rows = [r for r in csv.DictReader((suite / "test_cases.csv").open()) if r["augmentation"] == "none"]
    root = get_settings().root
    out_dir = suite / "scans_joined"
    out_dir.mkdir(exist_ok=True)
    ids = []
    for base, prof_file in PROFILES.items():
        if args.only and base not in args.only.split(","):
            continue
        pages = sorted((r for r in rows if r["base_test_case"] == base), key=lambda r: r["test_id"])
        missing = [r["test_id"] for r in pages
                   if not (suite / "scans_pdf" / f"{Path(r['image']).stem}_adobe.pdf").exists()]
        if missing:
            print(f"{base}: skipped, not scanned yet: {', '.join(missing)}")
            continue
        joined = pymupdf.open()
        for r in pages:
            src = pymupdf.open(suite / "scans_pdf" / f"{Path(r['image']).stem}_adobe.pdf")
            joined.insert_pdf(src, from_page=0, to_page=0)   # Adobe Scan adds nothing else, but keep one page each
        name = f"{NAMES[base]}_adobe_scan_android.pdf"
        out = out_dir / name
        joined.save(out)
        words = sum(len(p.get_text("words")) for p in joined)
        print(f"{base}: joined {len(pages)} Adobe Scan pages into {name} ({words} words in the text layer)")
        profile = json.loads((root / "data/user_documents/profiles" / prof_file).read_text())
        profile["document_name"] = profile["document_name"] + " (Adobe Scan Android)"
        doc = FolderDocument(name, "", name, out.read_bytes(), [name])
        ids += create_runs([doc], 1, profile.get("language", "english"), profile, engine="scan_text")
    if not ids:
        return 1
    process_runs(ids, progress=lambda frac, msg: print(f"  [{frac:5.0%}] {msg}"))
    for rid in ids:
        rep = get_report(rid)
        if not rep:
            print(f"run {rid}: failed")
            continue
        s = rep["summary"]
        print(f"\n{rep['document_name']} run {rid}: pages {s['pages']}  cases {s['case_counts']}  "
              f"master char accuracy {s['master_char_accuracy']}  avg test-page char accuracy {s['avg_char_accuracy_test_pages']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
