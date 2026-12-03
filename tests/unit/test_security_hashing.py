import pytest

from src.security import (RateLimiter, ValidationError, ensure_within, redact_secrets, safe_filename,
                          sanitize_error, sha256_bytes, sha256_file, validate_upload)

PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 32


def test_sha256(tmp_path):
    p = tmp_path / "f.bin"
    p.write_bytes(b"hello")
    expected = "2cf24dba5fb0a30e26e83b2ac5b9e29e1b161e5c1fa7425e73043362938b9824"
    assert sha256_bytes(b"hello") == expected == sha256_file(p)


@pytest.mark.parametrize("raw,clean", [
    ("../../etc/passwd", "passwd"), ("..\\..\\win.ini", "win.ini"), ("my scan (1).PNG", "my_scan_1_.png"),
    ("", "upload"), ("....", "upload"), ("a/b/c.pdf", "c.pdf"),
])
def test_safe_filename(raw, clean):
    assert safe_filename(raw) == clean


def test_validate_upload_ok():
    assert validate_upload("x.png", PNG, ["png"], 1) == "png"


@pytest.mark.parametrize("name,data,msg", [
    ("x.exe", PNG, "Unsupported"), ("x.png", b"", "empty"), ("x.pdf", PNG, "does not match"),
    ("x.png", PNG + b"0" * (2 * 1024 * 1024), "exceeds"),
])
def test_validate_upload_rejects(name, data, msg):
    with pytest.raises(ValidationError, match=msg):
        validate_upload(name, data, ["png", "pdf"], 1)


def test_path_traversal_guard(tmp_path):
    assert ensure_within(tmp_path, tmp_path / "a" / "b") == (tmp_path / "a" / "b").resolve()
    with pytest.raises(ValidationError):
        ensure_within(tmp_path, tmp_path / ".." / "outside")


def test_redaction(monkeypatch):
    monkeypatch.setenv("ADOBE_CLIENT_SECRET", "p8e-SUPERSECRETVALUE")
    s = redact_secrets("Authorization: Bearer abc.def.ghi secret=p8e-SUPERSECRETVALUE &X-Amz-Signature=deadbeef")
    assert "abc.def.ghi" not in s and "SUPERSECRET" not in s and "deadbeef" not in s


def test_sanitize_error_hides_paths():
    msg = sanitize_error(FileNotFoundError("/Users/someone/project/storage/scans/x.pdf missing"))
    assert "/Users" not in msg and "[path]" in msg


def test_rate_limiter():
    rl = RateLimiter(2)
    assert rl.allow("a") and rl.allow("a") and not rl.allow("a") and rl.allow("b")
