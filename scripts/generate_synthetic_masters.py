#!/usr/bin/env python3
"""Render fictional master documents (with full-page ground truth) for the five
project document types, plus the special scans used by negative tests:

  data/masters/SYN_*/                 master.pdf, clean.png, ground_truth.json
  data/holdout/<id>/                  documents deliberately NOT registered as masters
  data/scanned/SYN_BANK_001/tampered_field.png   bank letter with an altered closing balance
  data/scanned/SYN_FORM_001/overexposed.png      near-blank scan (OCR failure test)
"""
import argparse
import io
import json

import _bootstrap  # noqa: F401
import numpy as np
from PIL import Image

from src.config import get_settings
from src.dataset.extract import _write_if_changed, _write_json_if_changed
from src.dataset.manifest import build_manifest
from src.synthetic.generator import GENERATORS, bank_letter, handout, render


def _png(img: Image.Image) -> bytes:
    buf = io.BytesIO()
    img.save(buf, format="PNG", dpi=(150, 150))
    return buf.getvalue()


def write_master(spec, folder):
    pdf, img, gt = render(spec)
    _write_if_changed(folder / "master.pdf", pdf)
    _write_if_changed(folder / "clean.png", _png(img))
    _write_json_if_changed(folder / "ground_truth.json", gt)
    return img, gt


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--per-type", type=int, default=2, help="registered masters per document type")
    args = ap.parse_args(argv)
    s = get_settings()
    data = s.data_dir
    count = 0
    for doc_type, gen in GENERATORS.items():
        for i in range(args.per_type):
            spec = gen(i)
            write_master(spec, data / "masters" / spec.master_id)
            count += 1
    print(f"rendered {count} synthetic masters")

    # Hold-out document: same type as registered handouts but never registered -> negative matching test
    hold = handout(args.per_type)
    pdf, img, gt = render(hold)
    folder = data / "holdout" / hold.master_id
    _write_if_changed(folder / "clean.png", _png(img))
    _write_json_if_changed(folder / "clean.json", {
        "source_master_id": hold.master_id, "condition": "clean", "origin": "holdout",
        "document_type": gt["document_type"], "language": gt["language"], "script": gt["script"],
        "fields": gt["fields"], "transcript": {"ground_truth_text": gt["ground_truth_text"], "fields": gt["fields"],
                                               "layout_metadata": gt["layout_metadata"]},
        "note": "Not registered as a master. The matcher should not accept any master for this scan."})

    # Look-alike hold-out: a bank letter on the SAME template as the registered bank letters but a
    # different customer/account. A matcher that only looks at layout would accept it -> wrong-document test.
    look = bank_letter(args.per_type)
    _pdf, limg, lgt = render(look)
    lfolder = data / "holdout" / look.master_id
    _write_if_changed(lfolder / "clean.png", _png(limg))
    _write_json_if_changed(lfolder / "clean.json", {
        "source_master_id": look.master_id, "condition": "clean", "origin": "holdout",
        "document_type": lgt["document_type"], "language": lgt["language"], "script": lgt["script"],
        "fields": lgt["fields"], "transcript": {"ground_truth_text": lgt["ground_truth_text"], "fields": lgt["fields"],
                                                "layout_metadata": lgt["layout_metadata"]},
        "note": "Look-alike of the registered bank letters (same template). Must not be matched to them."})

    # Tampered copy of SYN_BANK_001: closing balance altered -> important-field failure test
    original = bank_letter(0)
    orig_gt = render(original)[2]
    true_bal = next(f["value"] for f in orig_gt["fields"] if f["key"] == "closing_balance")
    tampered_val = "$" + str(int(float(true_bal.strip("$").replace(",", "")) + 900)) + ".00"
    tspec = bank_letter(0, override={"closing_balance": tampered_val})
    _pdf, timg, tgt = render(tspec)
    tfolder = data / "scanned" / original.master_id
    _write_if_changed(tfolder / "tampered_field.png", _png(timg))
    _write_json_if_changed(tfolder / "tampered_field.json", {
        "source_master_id": original.master_id, "condition": "tampered_field", "origin": "special",
        "random_seed": None, "augmentation_parameters": {"field": "closing_balance", "master_value": true_bal,
                                                         "printed_value": tampered_val},
        "fields": orig_gt["fields"],
        "transcript": {"ground_truth_text": tgt["ground_truth_text"], "fields": tgt["fields"],
                       "layout_metadata": tgt["layout_metadata"]},
        "note": "The printed closing balance differs from the master. Field validation must FAIL."})

    # Over-exposed / blank scan of SYN_FORM_001 -> OCR failure test
    fimg = Image.open(data / "masters" / "SYN_FORM_001" / "clean.png").convert("RGB")
    arr = np.asarray(fimg, dtype=np.float32) / 255.0
    washed = 1.0 - (1.0 - arr) * 0.04          # keep 4% of the ink: practically blank
    wimg = Image.fromarray((washed * 255).astype(np.uint8))
    ffolder = data / "scanned" / "SYN_FORM_001"
    _write_if_changed(ffolder / "overexposed.png", _png(wimg))
    _write_json_if_changed(ffolder / "overexposed.json", {
        "source_master_id": "SYN_FORM_001", "condition": "overexposed", "origin": "special",
        "random_seed": None, "augmentation_parameters": {"ink_retained": 0.04},
        "note": "Scanner lamp over-exposure: almost no ink left. OCR is expected to return no text."})

    rows = build_manifest(data, s.root, data / "manifest.csv")
    print(f"manifest: {len(rows)} rows")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
