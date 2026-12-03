#!/usr/bin/env python3
"""Download Gritworks/docling-degraded-scan-bench (or a subset) into data/raw/.

Examples
  python scripts/download_dataset.py --max-pages 8                 # small stratified sample
  python scripts/download_dataset.py --splits synthetic            # whole synthetic split (~290 MB)
  python scripts/download_dataset.py --conditions clean blur fax   # keep only these conditions on disk
  python scripts/download_dataset.py --languages hindi --extract   # Hindi pages, then extract images

Re-running is safe: already-downloaded shards are skipped.
"""
import argparse

import _bootstrap  # noqa: F401

from src.config import get_settings
from src.dataset import hf


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--splits", nargs="+", default=["synthetic"], choices=["synthetic", "native"])
    ap.add_argument("--conditions", nargs="+", help="keep only these conditions (clean is always kept)")
    ap.add_argument("--languages", nargs="+", help="e.g. english hindi marathi bengali")
    ap.add_argument("--families", nargs="+", help="dataset families, e.g. bank_statement")
    ap.add_argument("--pages", nargs="+", help="explicit page_ids")
    ap.add_argument("--max-pages", type=int, help="stratified sample size (covers every script first)")
    ap.add_argument("--refresh-index", action="store_true")
    ap.add_argument("--extract", action="store_true", help="run extract_dataset_images afterwards")
    args = ap.parse_args(argv)

    raw = get_settings().data_dir / "raw"
    print(f"Indexing {hf.DATASET_ID} (metadata columns only) ...")
    index = hf.build_index(raw, splits=args.splits, refresh=args.refresh_index)
    pages = hf.select_pages(index, max_pages=args.max_pages, languages=args.languages,
                            families=args.families, page_ids=args.pages)
    if not pages:
        print("No pages match the filters.")
        return 1
    conds = set(args.conditions or []) | ({"clean"} if args.conditions else set())
    shard_set = sorted({r["shard"] for r in index if r["page_id"] in pages
                        and (not conds or r["condition"] in conds or r["condition"].startswith("native:"))})
    print(f"Selected {len(pages)} pages across {len(shard_set)} shards")
    filter_pages = pages if args.max_pages or args.languages or args.families or args.pages else None
    hf.download_shards(raw, shard_set, conditions=conds or None, page_ids=filter_pages)
    (raw / "selection.json").write_text(__import__("json").dumps({"pages": pages, "splits": args.splits,
                                                                 "conditions": sorted(conds)}, indent=2))
    print(f"Done. Raw shards are in {raw}")
    if args.extract:
        import extract_dataset_images
        return extract_dataset_images.main(["--pages", *pages] + (["--conditions", *conds] if conds else []))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
