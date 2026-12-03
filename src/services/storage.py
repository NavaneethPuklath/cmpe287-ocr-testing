"""Storage layout under ``storage/`` and safe write helpers."""
from __future__ import annotations

import secrets
import shutil
import tempfile
from contextlib import contextmanager
from pathlib import Path

from ..config import get_settings
from ..security import ensure_within


def storage_root() -> Path:
    p = get_settings().storage_dir
    p.mkdir(parents=True, exist_ok=True)
    return p


def new_id(prefix: str) -> str:
    return f"{prefix}_{secrets.token_hex(4).upper()}"


def area(*parts: str) -> Path:
    root = storage_root()
    p = ensure_within(root, root.joinpath(*parts))
    p.mkdir(parents=True, exist_ok=True)
    return p


def write_once(path: Path, data: bytes) -> Path:
    """Create a file that must not already exist (originals are never overwritten)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "xb") as fh:
        fh.write(data)
    return path


@contextmanager
def temp_dir():
    """Temporary working directory that is always removed."""
    root = area("tmp")
    d = Path(tempfile.mkdtemp(dir=root))
    try:
        yield d
    finally:
        shutil.rmtree(d, ignore_errors=True)


def rel(path: str | Path | None) -> str | None:
    """Project-relative path for storage in the DB (never exposed in public responses)."""
    if path is None:
        return None
    root = get_settings().root
    p = Path(path).resolve()
    try:
        return p.relative_to(root.resolve()).as_posix()
    except ValueError:
        return str(p)


def abs_path(stored: str | None) -> Path | None:
    if not stored:
        return None
    p = Path(stored)
    return p if p.is_absolute() else get_settings().root / p
