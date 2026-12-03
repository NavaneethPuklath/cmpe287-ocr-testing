#!/usr/bin/env python3
"""Generate deterministic degraded scans for every master in data/masters.

  * all masters      -> wrinkled, show_through, spine_skew, faded_print, rotation
  * synthetic masters -> also blur, skew, photocopy, low_light, fax (dataset recipes)

Outputs data/scanned/<master_id>/<condition>.png + .json (seed + parameters) and
before/after previews in data/previews/. Masters are never modified. Re-running
with the same --seed reproduces identical files.
"""
import argparse
import io
import json

import _bootstrap  # noqa: F401
from PIL import Image

from src.augmentation import DEFAULT_SEVERITY, PROJECT_AUGMENTATIONS, STANDARD_AUGMENTATIONS, derive_seed, make_preview, run_augmentation
from src.config import get_settings
from src.dataset.extract import _write_if_changed, _write_json_if_changed
from src.dataset.manifest import build_manifest


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--seed", type=int, default=12345, help="global seed mixed into every per-image seed")
    ap.add_argument("--conditions", nargs="+", help="restrict to these conditions")
    ap.add_argument("--masters", nargs="+", help="restrict to these master ids")
    ap.add_argument("--no-previews", action="store_true")
    args = ap.parse_args(argv)
    s = get_settings()
    data = s.data_dir
    written = skipped = 0
    for gt_path in sorted((data / "masters").glob("*/ground_truth.json")):
        gt = json.loads(gt_path.read_text())
        mid = gt["master_id"]
        if args.masters and mid not in args.masters:
            continue
        augs = dict(PROJECT_AUGMENTATIONS)
        if gt.get("source") == "synthetic":
            augs.update(STANDARD_AUGMENTATIONS)
        clean = Image.open(gt_path.parent / "clean.png").convert("RGB")
        clean.info["dpi"] = (150, 150)
        for cond, fn in augs.items():
            if args.conditions and cond not in args.conditions:
                continue
            seed = derive_seed(mid, cond, args.seed)
            res = run_augmentation(fn, cond, clean, mid, seed, DEFAULT_SEVERITY[cond])
            res.metadata.update({"origin": "augmentation", "language": gt["language"], "script": gt.get("script"),
                                 "fields": gt.get("fields", []),
                                 "note": "field boxes are the master's (not transformed)"})
            buf = io.BytesIO()
            res.image.save(buf, format="PNG", dpi=(150, 150))
            out = data / "scanned" / mid / f"{cond}.png"
            changed = _write_if_changed(out, buf.getvalue())
            _write_json_if_changed(out.with_suffix(".json"), res.metadata)
            if not args.no_previews:
                prev = data / "previews" / mid / f"{cond}.jpg"
                if changed or not prev.exists():
                    make_preview(clean, res.image, prev)
            written += changed
            skipped += not changed
        print(f"  {mid}: {len(augs)} conditions")
    rows = build_manifest(data, s.root, data / "manifest.csv")
    print(f"written={written} unchanged={skipped}; manifest: {len(rows)} rows")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
