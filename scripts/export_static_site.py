#!/usr/bin/env python3
"""Export a read-only snapshot of the dashboard as a static site (for GitHub Pages).

The app's own API is called in-process and every response the read-only views need is saved as
JSON under <out>/data/ (GET /api/x/y -> data/x/y.json). The page runs in "static mode"
(<html data-static="1">), which reads those files and only shows the Dashboard and Adobe Scan D3 tabs.
D3 input images are re-encoded as web-sized JPEGs.

  python scripts/export_static_site.py                    # -> site/
  python scripts/export_static_site.py --out /tmp/site --max-image 1400
"""
import argparse
import json
import shutil
import time
from pathlib import Path

import _bootstrap  # noqa: F401
from fastapi.testclient import TestClient
from PIL import Image

from src.config import get_settings
from src.d3 import results as d3

REPO = "https://github.com/NavaneethPuklath/cmpe287-ocr-testing"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--out", type=Path, default=Path("site"))
    ap.add_argument("--max-image", type=int, default=1600, help="longest side of exported images (px)")
    args = ap.parse_args(argv)
    root = get_settings().root
    out = args.out if args.out.is_absolute() else root / args.out
    if out.exists():
        shutil.rmtree(out)
    (out / "static").mkdir(parents=True)

    import src.api.app as app_module
    client = TestClient(app_module.app)

    def save(api_path: str) -> dict:
        r = client.get(api_path)
        r.raise_for_status()
        p = out / ("data" + api_path[len("/api"):] + ".json")
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(r.json(), ensure_ascii=False))
        return r.json()

    # page + assets (absolute /static/ links become relative so the site works under /<repo>/)
    html = (root / "web" / "index.html").read_text()
    html = html.replace('<html lang="en">', '<html lang="en" data-static="1">', 1).replace('"/static/', '"static/')
    (out / "index.html").write_text(html)
    for f in ("app.js", "styles.css"):
        shutil.copy(root / "web" / f, out / "static" / f)
    (out / ".nojekyll").write_text("")

    (out / "data").mkdir()
    (out / "data" / "meta.json").write_text(json.dumps(
        {"generated": time.strftime("%Y-%m-%d %H:%M %Z"), "repo": REPO}))
    save("/api/health")
    save("/api/doctests/dashboard")
    save("/api/doctests/engines")
    save("/api/d3")
    n_img = n_txt = 0
    for suite in d3.SUITES:
        data = save(f"/api/d3/{suite}")
        for c in data["cases"]:
            tid = c["test_id"]
            if c["scored"]:
                save(f"/api/d3/{suite}/cases/{tid}/text")
                n_txt += 1
            found = d3.image_path(suite, tid)
            if found:
                img = Image.open(found[0]).convert("RGB")
                img.thumbnail((args.max_image, args.max_image))
                dest = out / "data" / "d3" / suite / "cases" / tid / "image.jpg"
                dest.parent.mkdir(parents=True, exist_ok=True)
                img.save(dest, "JPEG", quality=82, optimize=True)
                n_img += 1
        print(f"{suite}: {len(data['cases'])} cases, {data['totals']['scored']} scored")
    size = sum(p.stat().st_size for p in out.rglob("*") if p.is_file()) / 1e6
    print(f"exported {n_txt} case texts and {n_img} images, {size:.1f} MB -> {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
