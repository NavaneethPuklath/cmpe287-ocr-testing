#!/usr/bin/env python3
"""Pre-flight checks: environment variables, credential leaks, data, dependencies.
Exit code 1 if a credential appears to be committed to source files."""
import os
import re
import sys

import _bootstrap  # noqa: F401

from src.config import ADOBE_ENV_VARS, ADOBE_REQUIRED_FOR_TOKEN, get_settings, missing_adobe_env_vars

SCAN_EXT = {".py", ".js", ".html", ".css", ".md", ".toml", ".json", ".txt", ".csv", ".example", ".ini", ".yml", ".yaml"}
SKIP_DIRS = {".venv", "venv", "data", "storage", "reports", "__pycache__", ".git", ".pytest_cache", "node_modules"}
PATTERNS = [
    (re.compile(r"(?i)(ADOBE_CLIENT_SECRET|client_secret)[ \t]*[=:][ \t]*[\"']?([A-Za-z0-9_\-]{16,})"), "client secret"),
    (re.compile(r"\bp8e-[A-Za-z0-9_\-]{20,}"), "Adobe secret (p8e-...)"),
    (re.compile(r"eyJ[A-Za-z0-9_\-]{20,}\.[A-Za-z0-9_\-]{20,}\.[A-Za-z0-9_\-]{10,}"), "JWT / access token"),
    (re.compile(r"(?i)ADOBE_CLIENT_ID[ \t]*=[ \t]*([a-f0-9]{32})"), "client id"),
]


def scan_for_secrets(root):
    hits = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
        for fn in filenames:
            p = os.path.join(dirpath, fn)
            if fn == ".env" or os.path.splitext(fn)[1] not in SCAN_EXT and not fn.endswith(".example"):
                continue
            try:
                text = open(p, encoding="utf-8", errors="ignore").read()
            except OSError:
                continue
            for rx, label in PATTERNS:
                for m in rx.finditer(text):
                    hits.append((os.path.relpath(p, root), label, text.count("\n", 0, m.start()) + 1))
    return hits


def main() -> int:
    s = get_settings()
    ok = True
    print("== Environment variables ==")
    missing = missing_adobe_env_vars()
    for k in ADOBE_ENV_VARS:
        state = "set" if os.environ.get(k) else "MISSING"
        need = "required for Adobe mode" if k in ADOBE_REQUIRED_FOR_TOKEN else "recorded only"
        print(f"  {k:24s} {state:8s} ({need})")
    if any(k in missing for k in ADOBE_REQUIRED_FOR_TOKEN):
        print("  -> Adobe credentials incomplete: the app will run in MOCK_MODE (OCR_PROVIDER=auto)")
    print(f"  OCR_PROVIDER = {s.ocr_provider}")
    print("\n== Credential leak scan (source files, .env excluded) ==")
    hits = scan_for_secrets(s.root)
    for f, label, line in hits:
        print(f"  POSSIBLE {label} in {f}:{line}")
        ok = False
    print("  none found" if not hits else "")
    gi = (s.root / ".gitignore").read_text() if (s.root / ".gitignore").exists() else ""
    print("\n== .gitignore ==")
    for needed in (".env", "data/raw/", "storage/"):
        print(f"  {needed:12s} {'ignored' if needed in gi else 'NOT IGNORED'}")
        ok &= needed in gi
    print("\n== Data ==")
    man = s.data_dir / "manifest.csv"
    print(f"  manifest.csv: {'present' if man.exists() else 'missing (run scripts/prepare_data.py)'}")
    print(f"  masters: {len(list((s.data_dir / 'masters').glob('*/ground_truth.json')))}")
    print("\n== Python ==")
    print(f"  {sys.version.split()[0]}")
    for mod in ("fastapi", "pymupdf", "cv2", "numpy", "PIL", "pyarrow", "fpdf", "matplotlib", "httpx"):
        try:
            __import__(mod)
            print(f"  {mod:10s} ok")
        except ImportError:
            print(f"  {mod:10s} MISSING")
            ok = False
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
