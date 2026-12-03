#!/usr/bin/env python3
"""One-shot data preparation: download a dataset sample, extract images, render
synthetic masters, generate augmentations, rebuild the manifest.

  python scripts/prepare_data.py                 # 8-page stratified sample (~95 MB download)
  python scripts/prepare_data.py --max-pages 37  # every synthetic page (~290 MB)
"""
import argparse

import _bootstrap  # noqa: F401

import augment_dataset
import download_dataset
import generate_synthetic_masters


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--max-pages", type=int, default=8)
    ap.add_argument("--skip-download", action="store_true")
    args = ap.parse_args(argv)
    if not args.skip_download:
        rc = download_dataset.main(["--max-pages", str(args.max_pages), "--extract"])
        if rc:
            return rc
    generate_synthetic_masters.main([])
    return augment_dataset.main([])


if __name__ == "__main__":
    raise SystemExit(main())
