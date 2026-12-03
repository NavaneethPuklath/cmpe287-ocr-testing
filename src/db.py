"""SQLite persistence (stdlib only). JSON-valued columns are stored as TEXT."""
from __future__ import annotations

import json
import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

from .config import get_settings

SCHEMA = """
CREATE TABLE IF NOT EXISTS masters (
    master_id TEXT PRIMARY KEY,
    document_name TEXT NOT NULL,
    document_type TEXT NOT NULL,
    language TEXT NOT NULL,
    script TEXT,
    page_count INTEGER NOT NULL,
    original_file_path TEXT NOT NULL,
    render_path TEXT,
    ground_truth_text TEXT,
    gt_coverage TEXT,
    expected_fields TEXT,
    layout_metadata TEXT,
    features TEXT,
    source TEXT,
    file_hash TEXT,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS scans (
    scan_id TEXT PRIMARY KEY,
    original_filename TEXT NOT NULL,
    file_path TEXT NOT NULL,
    processed_pdf_path TEXT,
    page_image_path TEXT,
    file_hash TEXT NOT NULL,
    file_type TEXT,
    page_count INTEGER,
    upload_time TEXT NOT NULL,
    source_condition TEXT,
    language TEXT,
    provenance TEXT
);
CREATE INDEX IF NOT EXISTS idx_scans_hash ON scans(file_hash);
CREATE TABLE IF NOT EXISTS results (
    result_id TEXT PRIMARY KEY,
    scan_id TEXT NOT NULL,
    test_case_id TEXT,
    expected_master_id TEXT,
    matched_master_id TEXT,
    status TEXT NOT NULL,
    ocr_mode TEXT,
    match_json TEXT,
    ocr_json TEXT,
    metrics_json TEXT,
    decision_json TEXT,
    condition TEXT,
    detected_condition TEXT,
    ocr_text_raw TEXT,
    ocr_text_normalized TEXT,
    processing_time_ms REAL,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_results_test ON results(test_case_id);
CREATE TABLE IF NOT EXISTS test_cases (
    test_case_id TEXT PRIMARY KEY,
    master_id TEXT,
    scanned_file TEXT NOT NULL,
    document_type TEXT,
    language TEXT,
    script TEXT,
    condition TEXT,
    category TEXT,
    file_type TEXT,
    expected_master_id TEXT,
    expected_fields TEXT,
    expected_result TEXT,
    actual_result TEXT,
    status TEXT,
    last_result_id TEXT,
    updated_at TEXT
);
CREATE TABLE IF NOT EXISTS workspace_items (
    item_id TEXT PRIMARY KEY,
    role TEXT NOT NULL,              -- master | test
    ref_id TEXT NOT NULL,            -- master_id or scan_id
    filename TEXT,
    expected_master_id TEXT,
    last_result_id TEXT,
    note TEXT,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS jobs (
    job_id TEXT PRIMARY KEY,
    kind TEXT,
    status TEXT,
    progress REAL,
    message TEXT,
    created_at TEXT,
    updated_at TEXT
);
"""

JSON_COLUMNS = {
    "expected_fields", "layout_metadata", "features", "provenance", "match_json",
    "ocr_json", "metrics_json", "decision_json",
}

_local = threading.local()
_init_lock = threading.Lock()
_initialised: set[str] = set()


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _connect(path: Path) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, timeout=30, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


def get_conn() -> sqlite3.Connection:
    path = get_settings().db_path
    key = str(path)
    conns = getattr(_local, "conns", None)
    if conns is None:
        conns = _local.conns = {}
    conn = conns.get(key)
    if conn is None:
        conn = conns[key] = _connect(path)
    if key not in _initialised:
        with _init_lock:
            conn.executescript(SCHEMA)
            conn.commit()
            _initialised.add(key)
    return conn


def reset_connections() -> None:
    conns = getattr(_local, "conns", {}) or {}
    for c in conns.values():
        c.close()
    _local.conns = {}
    _initialised.clear()


@contextmanager
def tx() -> Iterator[sqlite3.Connection]:
    conn = get_conn()
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise


def _encode(row: dict[str, Any]) -> dict[str, Any]:
    out = {}
    for k, v in row.items():
        if k in JSON_COLUMNS and v is not None and not isinstance(v, str):
            v = json.dumps(v, ensure_ascii=False)
        out[k] = v
    return out


def decode(row: sqlite3.Row | None) -> dict[str, Any] | None:
    if row is None:
        return None
    d = dict(row)
    for k in JSON_COLUMNS & d.keys():
        if d[k]:
            try:
                d[k] = json.loads(d[k])
            except (TypeError, ValueError):
                pass
    return d


def insert(table: str, row: dict[str, Any], replace: bool = False) -> None:
    row = _encode(row)
    cols = ",".join(row)
    qs = ",".join("?" for _ in row)
    verb = "INSERT OR REPLACE" if replace else "INSERT"
    with tx() as c:
        c.execute(f"{verb} INTO {table} ({cols}) VALUES ({qs})", list(row.values()))


def update(table: str, key_col: str, key: str, values: dict[str, Any]) -> None:
    values = _encode(values)
    sets = ",".join(f"{k}=?" for k in values)
    with tx() as c:
        c.execute(f"UPDATE {table} SET {sets} WHERE {key_col}=?", [*values.values(), key])


def fetch_one(sql: str, params: tuple | list = ()) -> dict[str, Any] | None:
    return decode(get_conn().execute(sql, params).fetchone())


def fetch_all(sql: str, params: tuple | list = ()) -> list[dict[str, Any]]:
    return [decode(r) for r in get_conn().execute(sql, params).fetchall()]  # type: ignore[misc]


def execute(sql: str, params: tuple | list = ()) -> None:
    with tx() as c:
        c.execute(sql, params)
