"""Security helpers: file validation, safe filenames, path containment, hashing,
log/error sanitization and a small in-memory rate limiter."""
from __future__ import annotations

import hashlib
import os
import re
import threading
import time
import unicodedata
from collections import defaultdict, deque
from pathlib import Path

# Magic-number signatures. Uploaded files are only ever *read* as data; nothing is executed.
_SIGNATURES: dict[str, tuple[bytes, ...]] = {
    "pdf": (b"%PDF-",),
    "png": (b"\x89PNG\r\n\x1a\n",),
    "jpg": (b"\xff\xd8\xff",),
    "jpeg": (b"\xff\xd8\xff",),
    "tif": (b"II*\x00", b"MM\x00*"),
    "tiff": (b"II*\x00", b"MM\x00*"),
}

IMAGE_EXTENSIONS = {"png", "jpg", "jpeg", "tif", "tiff"}


class ValidationError(ValueError):
    """Raised for client-side input problems. Its message is safe to show to users."""


def safe_filename(name: str, default: str = "upload") -> str:
    """Return a filename with no directory components or unusual characters."""
    name = unicodedata.normalize("NFKC", name or "")
    name = name.replace("\\", "/").split("/")[-1]  # drop any path component
    name = re.sub(r"[^A-Za-z0-9._-]+", "_", name).strip("._")
    if not name:
        name = default
    stem, dot, ext = name.rpartition(".")
    if not dot:
        stem, ext = name, ""
    stem = stem[:80] or default
    return f"{stem}.{ext.lower()}" if ext else stem


def file_extension(name: str) -> str:
    return Path(name).suffix.lower().lstrip(".")


def validate_upload(filename: str, data: bytes, allowed: list[str], max_mb: float) -> str:
    """Validate extension, size and magic bytes. Returns the normalised extension."""
    ext = file_extension(filename)
    if ext not in allowed:
        raise ValidationError(f"Unsupported file type '.{ext}'. Allowed: {', '.join(allowed)}")
    if not data:
        raise ValidationError("Uploaded file is empty")
    if len(data) > max_mb * 1024 * 1024:
        raise ValidationError(f"File exceeds the {max_mb:g} MB limit")
    sigs = _SIGNATURES.get(ext, ())
    if sigs and not any(data.startswith(s) for s in sigs):
        raise ValidationError(f"File content does not match its '.{ext}' extension")
    return ext


def ensure_within(base: Path, target: Path) -> Path:
    """Resolve ``target`` and make sure it stays inside ``base`` (path traversal guard)."""
    base_r = base.resolve()
    target_r = target.resolve()
    if target_r != base_r and base_r not in target_r.parents:
        raise ValidationError("Invalid path")
    return target_r


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: str | os.PathLike, chunk: int = 1 << 20) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for block in iter(lambda: fh.read(chunk), b""):
            h.update(block)
    return h.hexdigest()


_SECRET_PATTERNS = [
    re.compile(r"(?i)(bearer\s+)[A-Za-z0-9._\-]+"),
    re.compile(r"(?i)(client_secret|access_token|x-api-key|authorization|token)([\"'=:\s]+)[^\s\"'&,}]+"),
    re.compile(r"(?i)(X-Amz-Signature|Signature)=[^&\s]+"),
]


def redact_secrets(text: str) -> str:
    """Remove credentials / tokens / presigned signatures from a string before logging."""
    out = str(text)
    for env_key in ("ADOBE_CLIENT_SECRET", "ADOBE_CLIENT_ID"):
        val = os.environ.get(env_key)
        if val and len(val) >= 6:
            out = out.replace(val, "[REDACTED]")
    out = _SECRET_PATTERNS[0].sub(r"\1[REDACTED]", out)
    out = _SECRET_PATTERNS[1].sub(r"\1\2[REDACTED]", out)
    out = _SECRET_PATTERNS[2].sub(r"\1=[REDACTED]", out)
    return out


def sanitize_error(exc: BaseException) -> str:
    """User-facing error text: no file system paths, no secrets, bounded length."""
    if isinstance(exc, ValidationError):
        msg = str(exc)
    else:
        msg = f"{type(exc).__name__}: {exc}"
    msg = redact_secrets(msg)
    msg = re.sub(r"(/[^\s'\"]+)+", "[path]", msg)
    return msg[:300]


class RateLimiter:
    """Sliding-window limiter keyed by client id."""

    def __init__(self, max_per_minute: int):
        self.max = max_per_minute
        self._hits: dict[str, deque] = defaultdict(deque)
        self._lock = threading.Lock()

    def allow(self, key: str) -> bool:
        if self.max <= 0:
            return True
        now = time.monotonic()
        with self._lock:
            q = self._hits[key]
            while q and now - q[0] > 60:
                q.popleft()
            if len(q) >= self.max:
                return False
            q.append(now)
            return True
