"""Turn a folder of scans into documents for the per-page test runner.

* Every PDF (and multi-page TIFF) is one document.
* Loose single images (PNG/JPG/TIFF) are grouped per sub-folder into one document, pages in
  natural filename order (``page2.jpg`` before ``page10.jpg``), so a folder of phone photos
  behaves like a scanned PDF: the first image is the master page. With ``images="separate"``
  every image is its own one-page document.

Both the command line (a folder on disk) and the web API (a folder picked in the browser,
uploaded as files plus their relative paths) use :func:`plan_documents`. Relative paths are
only used for grouping and display; they are never used to build a server-side path.
"""
from __future__ import annotations

import io
import os
import re
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

from PIL import Image

from ..imaging.pdf_utils import image_dpi
from ..security import IMAGE_EXTENSIONS, file_extension

MAX_FOLDER_FILES = 200
MAX_FOLDER_MB = 600
SKIP_NAMES = {"thumbs.db", "desktop.ini"}


@dataclass
class FolderDocument:
    name: str                 # display name, e.g. "batch1/scan_2.pdf" or "phone (3 images)"
    folder: str               # relative folder ("" for the top level)
    filename: str             # filename handed to upload validation (extension decides the type)
    data: bytes
    sources: list[str] = field(default_factory=list)


@dataclass
class FolderPlan:
    documents: list[FolderDocument]
    skipped: list[dict]       # {"path", "reason"}

    def to_dict(self) -> dict:
        return {"documents": [{"name": d.name, "folder": d.folder, "sources": d.sources} for d in self.documents],
                "skipped": self.skipped}


def clean_relpath(path: str) -> str:
    """Normalise a client-supplied relative path for display/grouping (no '..', no root, no drive)."""
    parts = [p for p in re.split(r"[\\/]+", path or "") if p not in ("", ".", "..")]
    parts = [re.sub(r"[\x00-\x1f]", "", p)[:120] for p in parts]
    if parts and re.fullmatch(r"[A-Za-z]:", parts[0]):
        parts = parts[1:]
    return "/".join(parts[-8:])


def natural_key(path: str) -> list:
    return [int(t) if t.isdigit() else t.lower() for t in re.split(r"(\d+)", path)]


def _hidden(rel: str) -> bool:
    return any(p.startswith(".") or p.startswith("__MACOSX") for p in rel.split("/")) or \
        PurePosixPath(rel).name.lower() in SKIP_NAMES


def scan_folder(root: Path, recursive: bool = True) -> tuple[list[tuple[str, Path]], list[dict]]:
    """List files under ``root`` (relative path, absolute path). Symlinks and hidden files are skipped."""
    root = root.expanduser().resolve()
    if not root.is_dir():
        raise NotADirectoryError(f"{root} is not a folder")
    found, skipped = [], []
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        dirnames[:] = sorted(d for d in dirnames if not d.startswith(".") and d != "__MACOSX") if recursive else []
        for fn in filenames:
            p = Path(dirpath) / fn
            rel = p.relative_to(root).as_posix()
            if _hidden(rel):
                continue
            if p.is_symlink():
                skipped.append({"path": rel, "reason": "symbolic link"})
                continue
            found.append((rel, p))
    found.sort(key=lambda t: natural_key(t[0]))
    return found, skipped


def _multi_frame(data: bytes) -> bool:
    try:
        with Image.open(io.BytesIO(data)) as im:
            return getattr(im, "n_frames", 1) > 1
    except Exception:
        return False


def _images_to_pdf_bytes(items: list[tuple[str, bytes]]) -> bytes:
    import pymupdf

    doc = pymupdf.open()
    for _rel, data in items:
        with Image.open(io.BytesIO(data)) as im:
            im.load()
            d = image_dpi(im)
            rgb = im.convert("RGB")
        buf = io.BytesIO()
        rgb.save(buf, format="PNG")
        page = doc.new_page(width=rgb.width * 72.0 / d, height=rgb.height * 72.0 / d)
        page.insert_image(page.rect, stream=buf.getvalue())
    out = doc.tobytes(deflate=True)
    doc.close()
    return out


def plan_documents(entries: list[tuple[str, bytes]], allowed: list[str], images: str = "group",
                   max_files: int = MAX_FOLDER_FILES, max_total_mb: float = MAX_FOLDER_MB) -> FolderPlan:
    """Group (relative path, bytes) entries into documents. Unsupported files are skipped, not fatal."""
    if images not in ("group", "separate"):
        raise ValueError("images must be 'group' or 'separate'")
    skipped: list[dict] = []
    usable: list[tuple[str, bytes]] = []
    total = 0
    for rel, data in sorted(((clean_relpath(r), d) for r, d in entries), key=lambda t: natural_key(t[0])):
        if not rel or _hidden(rel):
            continue
        ext = file_extension(rel)
        if ext not in allowed:
            skipped.append({"path": rel, "reason": f"unsupported type '.{ext}'" if ext else "no file extension"})
            continue
        if not data:
            skipped.append({"path": rel, "reason": "empty file"})
            continue
        if len(usable) >= max_files:
            skipped.append({"path": rel, "reason": f"over the {max_files}-file limit"})
            continue
        total += len(data)
        if total > max_total_mb * 1024 * 1024:
            skipped.append({"path": rel, "reason": f"over the {max_total_mb:g} MB folder limit"})
            total -= len(data)
            continue
        usable.append((rel, data))

    docs: list[FolderDocument] = []
    groups: dict[str, list[tuple[str, bytes]]] = {}
    for rel, data in usable:
        parent = PurePosixPath(rel).parent.as_posix()
        folder = "" if parent == "." else parent
        ext = file_extension(rel)
        if ext in IMAGE_EXTENSIONS and images == "group" and not _multi_frame(data):
            groups.setdefault(folder, []).append((rel, data))
        else:
            docs.append(FolderDocument(rel, folder, PurePosixPath(rel).name, data, [rel]))

    for folder, items in groups.items():
        if len(items) == 1:
            rel, data = items[0]
            docs.append(FolderDocument(rel, folder, PurePosixPath(rel).name, data, [rel]))
            continue
        label = PurePosixPath(folder).name if folder else "images"
        try:
            pdf = _images_to_pdf_bytes(items)
        except Exception:
            # a corrupt image: fall back to one document per image so the rest still runs
            for rel, data in items:
                docs.append(FolderDocument(rel, folder, PurePosixPath(rel).name, data, [rel]))
            continue
        name = f"{folder or 'images'} ({len(items)} images)"
        docs.append(FolderDocument(name, folder, f"{label}.pdf", pdf, [r for r, _ in items]))

    docs.sort(key=lambda d: natural_key(d.name))
    return FolderPlan(docs, skipped)


def plan_local_folder(root: Path, allowed: list[str], images: str = "group", recursive: bool = True) -> FolderPlan:
    files, skipped = scan_folder(root, recursive)
    entries = []
    for rel, p in files:
        if file_extension(rel) in allowed:
            entries.append((rel, p.read_bytes()))
        else:
            entries.append((rel, b"x"))          # reported as unsupported without reading it
    plan = plan_documents(entries, allowed, images)
    plan.skipped = skipped + plan.skipped
    return plan
