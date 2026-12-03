#!/usr/bin/env python3
"""Register prepared masters, generate test cases, execute them end to end and
write CSV / JSON / PDF reports plus coverage to reports/.

  python scripts/run_test_suite.py                       # all test cases, provider auto (mock w/o creds)
  python scripts/run_test_suite.py --limit 10            # first 10 test cases
  python scripts/run_test_suite.py --provider adobe --condition skew --limit 5   # spend 5 Adobe runs
"""
import argparse
import json
import time

import _bootstrap  # noqa: F401

from src.config import get_settings
from src.ocr.factory import resolve_mode
from src.reports.coverage import compute_coverage, coverage_text
from src.reports.export import write_all
from src.services.masters import register_all_prepared
from src.testing.generator import generate_test_cases
from src.testing.runner import run_test_cases


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--provider", choices=["auto", "mock", "adobe"], default=None)
    ap.add_argument("--limit", type=int)
    ap.add_argument("--condition")
    ap.add_argument("--document-type")
    ap.add_argument("--category")
    ap.add_argument("--language")
    ap.add_argument("--only-not-run", action="store_true")
    args = ap.parse_args(argv)
    s = get_settings()
    mode = resolve_mode(s, args.provider)
    print(f"OCR provider: {mode.upper()}" + ("  (MOCK_MODE - simulated OCR, not Adobe)" if mode == "mock" else ""))
    print("Registering masters:", json.dumps({k: v for k, v in register_all_prepared().items() if k != "master_ids"}))
    cases = generate_test_cases()
    print(f"Generated {len(cases)} test cases -> data/manifests/test_manifest.csv")
    t0 = time.perf_counter()

    def progress(i, n, r):
        print(f"  [{i:3d}/{n}] {r['test_id'][:58]:58s} {r['status']:15s} match={r['match_score']:.2f} "
              f"acc={'-' if r['character_accuracy'] is None else f'{r['character_accuracy']:.3f}'} "
              f"{r['validation']}")

    run_test_cases(limit=args.limit, provider=args.provider, only_not_run=args.only_not_run, progress=progress,
                   condition=args.condition, document_type=args.document_type, category=args.category,
                   language=args.language)
    print(f"Executed in {time.perf_counter() - t0:.1f}s")
    paths = write_all()
    print("\n" + coverage_text(compute_coverage()))
    print("\nReports:")
    for k, p in paths.items():
        print(f"  {k:9s} {p.relative_to(s.root)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
