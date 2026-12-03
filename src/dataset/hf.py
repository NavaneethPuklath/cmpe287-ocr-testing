"""Hugging Face download helpers for Gritworks/docling-degraded-scan-bench.

The dataset is a set of Parquet shards with the page image embedded in each row.
To let users download only some pages, we first build a lightweight *index* by
reading just the metadata columns of every shard over HTTP range requests (the
image column is never transferred), then download only the shards we need.
"""
from __future__ import annotations

import io
import json
import time
from pathlib import Path
from typing import Iterable

import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq
import requests

DATASET_ID = "Gritworks/docling-degraded-scan-bench"
API_TREE = f"https://huggingface.co/api/datasets/{DATASET_ID}/tree/main/data"
RESOLVE = f"https://huggingface.co/datasets/{DATASET_ID}/resolve/main/"
USER_AGENT = "cmpe287-ocr-testing/1.0 (dataset downloader)"
INDEX_COLUMNS = ["page_id", "condition", "pack", "family", "language", "script", "page"]


def _session() -> requests.Session:
    s = requests.Session()
    s.headers["User-Agent"] = USER_AGENT
    return s


def list_shards(session: requests.Session | None = None) -> list[dict]:
    s = session or _session()
    r = s.get(API_TREE, timeout=30)
    r.raise_for_status()
    shards = []
    for item in r.json():
        path = item.get("path", "")
        if path.endswith(".parquet"):
            split = Path(path).name.split("-")[0]
            shards.append({"path": path, "split": split, "size": item.get("size"),
                           "oid": item.get("oid") or item.get("lfs", {}).get("oid")})
    return sorted(shards, key=lambda x: x["path"])


class HTTPRangeFile(io.RawIOBase):
    """Seekable read-only file over HTTP range requests (enough for pyarrow footers)."""

    def __init__(self, url: str, session: requests.Session):
        self.session = session
        head = session.head(url, allow_redirects=True, timeout=30)
        head.raise_for_status()
        self.url = head.url
        self.size = int(head.headers["Content-Length"])
        self.pos = 0

    def readable(self) -> bool:
        return True

    def seekable(self) -> bool:
        return True

    def tell(self) -> int:
        return self.pos

    def seek(self, offset: int, whence: int = 0) -> int:
        base = {0: 0, 1: self.pos, 2: self.size}[whence]
        self.pos = max(0, base + offset)
        return self.pos

    def readinto(self, b) -> int:
        if self.pos >= self.size:
            return 0
        end = min(self.size, self.pos + len(b)) - 1
        r = self.session.get(self.url, headers={"Range": f"bytes={self.pos}-{end}"}, timeout=60)
        r.raise_for_status()
        data = r.content
        n = len(data)
        b[:n] = data
        self.pos += n
        return n


def build_index(raw_dir: Path, splits: Iterable[str] = ("synthetic", "native"), refresh: bool = False,
                log=print) -> list[dict]:
    """Return one record per dataset row (metadata only) with its shard path. Cached."""
    raw_dir.mkdir(parents=True, exist_ok=True)
    cache = raw_dir / "index.json"
    if cache.exists() and not refresh:
        rows = json.loads(cache.read_text())
        if {r["split"] for r in rows} >= set(splits):
            return [r for r in rows if r["split"] in splits]
    s = _session()
    rows: list[dict] = []
    for shard in list_shards(s):
        if shard["split"] not in splits:
            continue
        local = raw_dir / shard["path"]
        src = local if local.exists() else HTTPRangeFile(RESOLVE + shard["path"], s)
        table = pq.ParquetFile(src).read(columns=INDEX_COLUMNS)
        for rec in table.to_pylist():
            rec["shard"] = shard["path"]
            rec["split"] = shard["split"]
            rows.append(rec)
        log(f"  indexed {shard['path']} ({table.num_rows} rows)")
    cache.write_text(json.dumps(rows, indent=1))
    return rows


def select_pages(index: list[dict], max_pages: int | None = None, languages: Iterable[str] | None = None,
                 families: Iterable[str] | None = None, page_ids: Iterable[str] | None = None) -> list[str]:
    """Pick page_ids. With ``max_pages`` the pick is stratified so that every script and
    as many families as possible are represented (round-robin over (script, family))."""
    langs = {l.lower() for l in languages} if languages else None
    fams = {f.lower() for f in families} if families else None
    wanted = set(page_ids) if page_ids else None
    pages: dict[str, dict] = {}
    for r in index:
        if wanted and r["page_id"] not in wanted:
            continue
        if langs and r["language"].lower() not in langs:
            continue
        if fams and r["family"].lower() not in fams:
            continue
        pages.setdefault(r["page_id"], r)
    ordered = sorted(pages)
    if not max_pages or max_pages >= len(ordered):
        return ordered
    buckets: dict[tuple, list[str]] = {}
    for pid in ordered:
        r = pages[pid]
        buckets.setdefault((r["script"], r["family"]), []).append(pid)
    # put non-Latin buckets first so small samples still cover Hindi
    keys = sorted(buckets, key=lambda k: (k[0] == "Latin", k))
    chosen: list[str] = []
    while len(chosen) < max_pages and any(buckets.values()):
        for k in keys:
            if buckets[k] and len(chosen) < max_pages:
                chosen.append(buckets[k].pop(0))
    return sorted(chosen)


def download_shards(raw_dir: Path, shard_paths: Iterable[str], conditions: Iterable[str] | None = None,
                    page_ids: Iterable[str] | None = None, log=print, retries: int = 3) -> list[Path]:
    """Download shards into ``raw_dir``. When ``conditions``/``page_ids`` filters are given,
    only the matching rows are kept on disk (written as ``<shard>.filtered.parquet``).
    Re-running skips shards that are already present and complete."""
    s = _session()
    conds = set(conditions) if conditions else None
    pids = set(page_ids) if page_ids else None
    out: list[Path] = []
    for shard in sorted(set(shard_paths)):
        full = raw_dir / shard
        target = full if not (conds or pids) else full.with_suffix(".filtered.parquet")
        if target.exists() and target.stat().st_size > 0:
            log(f"  skip {shard} (already downloaded)")
            out.append(target)
            continue
        full.parent.mkdir(parents=True, exist_ok=True)
        tmp = full.with_suffix(".part")
        for attempt in range(1, retries + 1):
            try:
                with s.get(RESOLVE + shard, stream=True, timeout=120) as r:
                    r.raise_for_status()
                    with open(tmp, "wb") as fh:
                        for chunk in r.iter_content(1 << 20):
                            fh.write(chunk)
                break
            except requests.RequestException as e:
                log(f"  retry {attempt}/{retries} for {shard}: {type(e).__name__}")
                time.sleep(2 * attempt)
        else:
            raise RuntimeError(f"failed to download {shard}")
        if conds or pids:
            table = pq.read_table(tmp)
            mask = None
            if conds:
                mask = pc.is_in(table["condition"], value_set=pa.array(sorted(conds)))
            if pids:
                m2 = pc.is_in(table["page_id"], value_set=pa.array(sorted(pids)))
                mask = m2 if mask is None else pc.and_(mask, m2)
            pq.write_table(table.filter(mask), target)
            tmp.unlink()
        else:
            tmp.replace(full)
        log(f"  downloaded {shard}")
        out.append(target)
    return out
