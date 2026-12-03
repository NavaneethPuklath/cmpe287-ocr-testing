#!/usr/bin/env python3
"""Extract embedded images from the downloaded Parquet shards into
data/masters/<id>/clean.png and data/scanned/<id>/<condition>.png, then rebuild
data/manifest.csv. Safe to re-run (unchanged files are not rewritten)."""
import argparse
import json

import _bootstrap  # noqa: F401

from src.config import get_settings
from src.dataset.extract import extract_rows
from src.dataset.manifest import build_manifest


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--conditions", nargs="+")
    ap.add_argument("--pages", nargs="+")
    args = ap.parse_args(argv)
    s = get_settings()
    raw = s.data_dir / "raw"
    files = sorted(raw.glob("data/*.parquet"))
    # prefer filtered shards where both exist
    by_shard = {}
    for f in files:
        key = f.name.replace(".filtered.parquet", ".parquet")
        if key not in by_shard or f.name.endswith(".filtered.parquet"):
            by_shard[key] = f
    if not by_shard:
        print("No shards in data/raw/data - run scripts/download_dataset.py first")
        return 1
    pages = args.pages
    if not pages and (raw / "selection.json").exists():
        pages = json.loads((raw / "selection.json").read_text()).get("pages")
    stats = extract_rows(by_shard.values(), s.data_dir, conditions=args.conditions, page_ids=pages)
    rows = build_manifest(s.data_dir, s.root, s.data_dir / "manifest.csv")
    print(json.dumps(stats))
    print(f"manifest: {len(rows)} rows -> data/manifest.csv")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
