"""Folder scanning: grouping of images into documents, skipping, path cleaning."""
import io

import pymupdf
import pytest
from PIL import Image

from src.doctest.folder import clean_relpath, natural_key, plan_documents, plan_local_folder, scan_folder

ALLOWED = ["pdf", "png", "jpg", "jpeg", "tif", "tiff"]


def png(color=200) -> bytes:
    b = io.BytesIO()
    Image.new("RGB", (60, 80), (color, color, color)).save(b, format="PNG")
    return b.getvalue()


def pdf(pages=2) -> bytes:
    d = pymupdf.open()
    for _ in range(pages):
        d.new_page()
    return d.tobytes()


def test_clean_relpath_strips_traversal_and_roots():
    assert clean_relpath("../../etc/passwd") == "etc/passwd"
    assert clean_relpath("/abs/x.pdf") == "abs/x.pdf"
    assert clean_relpath("C:\\scans\\a.pdf") == "scans/a.pdf"
    assert clean_relpath("a/./b/../c.pdf") == "a/b/c.pdf"


def test_natural_order():
    names = ["IMG_10.jpg", "IMG_2.jpg", "IMG_1.jpg"]
    assert sorted(names, key=natural_key) == ["IMG_1.jpg", "IMG_2.jpg", "IMG_10.jpg"]


def test_plan_groups_images_per_folder_and_keeps_pdfs():
    entries = [("scans/doc.pdf", pdf(3)), ("scans/phone/IMG_10.png", png()), ("scans/phone/IMG_2.png", png()),
               ("scans/phone/IMG_1.png", png()), ("scans/single/only.png", png()), ("scans/readme.txt", b"hi"),
               ("scans/.DS_Store", b"x"), ("scans/empty.pdf", b"")]
    plan = plan_documents(entries, ALLOWED)
    names = [d.name for d in plan.documents]
    assert names == ["scans/doc.pdf", "scans/phone (3 images)", "scans/single/only.png"]
    grouped = plan.documents[1]
    assert grouped.filename.endswith(".pdf") and grouped.folder == "scans/phone"
    assert grouped.sources == ["scans/phone/IMG_1.png", "scans/phone/IMG_2.png", "scans/phone/IMG_10.png"]
    with pymupdf.open(stream=grouped.data, filetype="pdf") as d:
        assert d.page_count == 3
    reasons = {s["path"]: s["reason"] for s in plan.skipped}
    assert "unsupported" in reasons["scans/readme.txt"] and reasons["scans/empty.pdf"] == "empty file"
    assert "scans/.DS_Store" not in reasons                      # hidden files are ignored silently


def test_plan_separate_images_and_limits():
    entries = [(f"f/{i}.png", png()) for i in range(5)]
    assert len(plan_documents(entries, ALLOWED, images="separate").documents) == 5
    plan = plan_documents(entries, ALLOWED, max_files=3)
    assert len(plan.documents) == 1 and len(plan.documents[0].sources) == 3 and len(plan.skipped) == 2
    with pytest.raises(ValueError):
        plan_documents(entries, ALLOWED, images="bogus")


def test_local_folder_scan(tmp_path):
    (tmp_path / "a" / "b").mkdir(parents=True)
    (tmp_path / "a" / "x.pdf").write_bytes(pdf())
    (tmp_path / "a" / "b" / "y.pdf").write_bytes(pdf())
    (tmp_path / ".hidden").mkdir()
    (tmp_path / ".hidden" / "z.pdf").write_bytes(pdf())
    (tmp_path / "link.pdf").symlink_to(tmp_path / "a" / "x.pdf")
    files, skipped = scan_folder(tmp_path)
    assert [r for r, _ in files] == ["a/b/y.pdf", "a/x.pdf"]
    assert skipped == [{"path": "link.pdf", "reason": "symbolic link"}]
    assert [r for r, _ in scan_folder(tmp_path, recursive=False)[0]] == []
    plan = plan_local_folder(tmp_path, ALLOWED)
    assert [d.name for d in plan.documents] == ["a/b/y.pdf", "a/x.pdf"]
