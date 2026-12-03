"""AdobeOCRProvider - Adobe PDF Services REST API (backend only).

Workflow:
  1. POST /token                       -> access token (cached until expiry)
  2. POST /assets + PUT uploadUri      -> upload the scanned PDF
  3. POST /operation/ocr               -> OCR job (searchable_image)
  4. GET  <location>                   -> poll until done / failed
  5. GET  downloadUri                  -> OCR-processed (searchable) PDF
  6. POST /operation/extractpdf        -> optional structured extraction of the OCR'd PDF
     (text elements in reading order, bounds, tables)
  7. results saved as JSON next to the scan

Credentials are read from environment variables only and are never logged.
"""
from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path

import httpx

from ..imaging.pdf_utils import pdf_page_count, pdf_text, pdf_text_blocks
from ..security import redact_secrets
from .base import OCRProvider, OCRResult


class AdobeAPIError(RuntimeError):
    def __init__(self, step: str, status: int | None, message: str):
        super().__init__(f"{step} failed (HTTP {status}): {redact_secrets(message)[:200]}")
        self.step = step
        self.status = status


class AdobeOCRProvider(OCRProvider):
    name = "adobe"
    mode = "ADOBE"

    def __init__(self, cfg: dict, locale_map: dict, client: httpx.Client | None = None):
        self.cfg = cfg
        self.locale_map = locale_map
        self.base = cfg.get("base_url", "https://pdf-services.adobe.io").rstrip("/")
        self.client = client or httpx.Client(timeout=cfg.get("request_timeout_s", 60))
        self._token: str | None = None
        self._token_exp = 0.0

    # -- helpers -------------------------------------------------------------------
    @property
    def client_id(self) -> str:
        return os.environ.get("ADOBE_CLIENT_ID", "")

    def _check(self, resp: httpx.Response, step: str, res: OCRResult) -> httpx.Response:
        res.api_status.append({"step": step, "http_status": resp.status_code, "ok": resp.is_success})
        if not resp.is_success:
            raise AdobeAPIError(step, resp.status_code, resp.text)
        return resp

    def get_token(self, res: OCRResult) -> str:
        if self._token and time.time() < self._token_exp - 60:
            return self._token
        resp = self.client.post(f"{self.base}/token", data={
            "client_id": self.client_id, "client_secret": os.environ.get("ADOBE_CLIENT_SECRET", "")})
        self._check(resp, "token", res)
        body = resp.json()
        self._token = body["access_token"]
        self._token_exp = time.time() + float(body.get("expires_in", 3600))
        return self._token

    def _headers(self, res: OCRResult) -> dict:
        return {"Authorization": f"Bearer {self.get_token(res)}", "x-api-key": self.client_id}

    def upload(self, path: str, res: OCRResult) -> str:
        resp = self.client.post(f"{self.base}/assets", headers=self._headers(res),
                                json={"mediaType": "application/pdf"})
        body = self._check(resp, "asset_create", res).json()
        with open(path, "rb") as fh:
            put = self.client.put(body["uploadUri"], content=fh.read(), headers={"Content-Type": "application/pdf"})
        self._check(put, "asset_upload", res)
        return body["assetID"]

    def submit_and_poll(self, operation: str, payload: dict, res: OCRResult) -> dict:
        resp = self.client.post(f"{self.base}/operation/{operation}", headers=self._headers(res), json=payload)
        self._check(resp, f"{operation}_submit", res)
        location = resp.headers.get("location") or resp.headers.get("Location")
        if not location:
            raise AdobeAPIError(f"{operation}_submit", resp.status_code, "missing job location header")
        deadline = time.time() + float(self.cfg.get("timeout_s", 240))
        interval = float(self.cfg.get("poll_interval_s", 2.0))
        while time.time() < deadline:
            poll = self.client.get(location, headers=self._headers(res))
            if not poll.is_success:
                self._check(poll, f"{operation}_poll", res)
            body = poll.json()
            status = str(body.get("status", "")).lower()
            if status == "done":
                res.api_status.append({"step": f"{operation}_poll", "http_status": poll.status_code, "ok": True})
                return body
            if status == "failed":
                err = body.get("error") or {}
                res.api_status.append({"step": f"{operation}_poll", "http_status": poll.status_code, "ok": False})
                raise AdobeAPIError(operation, err.get("status"), f"{err.get('code')}: {err.get('message')}")
            time.sleep(interval)
        raise AdobeAPIError(operation, None, "job timed out")

    def download(self, uri: str, dest: Path, res: OCRResult, step: str) -> Path:
        resp = self.client.get(uri)
        self._check(resp, step, res)
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(resp.content)
        return dest

    # -- main ------------------------------------------------------------------------
    def process_document(self, file_path: str, language: str, work_dir: str | None = None) -> OCRResult:
        t0 = time.perf_counter()
        lang = (language or "en").lower()
        locale = self.locale_map.get(lang, "en-US")
        res = OCRResult(provider=self.name, mode=self.mode, ok=False, language_requested=language, locale_used=locale)
        if lang not in ("en", "english") and locale == "en-US":
            res.warnings.append(f"Adobe OCR has no locale for '{language}'; used en-US. Expect poor accuracy on "
                                "non-Latin script.")
        out_dir = Path(work_dir or Path(file_path).parent)
        try:
            asset_id = self.upload(file_path, res)
            job = self.submit_and_poll("ocr", {"assetID": asset_id, "ocrLang": locale,
                                               "ocrType": self.cfg.get("ocr_type", "searchable_image")}, res)
            asset = job.get("asset") or {}
            ocr_pdf = self.download(asset["downloadUri"], out_dir / "adobe_ocr.pdf", res, "ocr_download")
            res.artifacts["ocr_pdf"] = str(ocr_pdf)
            res.page_count = pdf_page_count(ocr_pdf)
            res.text = pdf_text(ocr_pdf)
            res.text_source = "ocr_pdf_text_layer"
            res.blocks = pdf_text_blocks(ocr_pdf)
            if self.cfg.get("run_extract", True):
                try:
                    self._extract(asset.get("assetID") or asset_id, out_dir, res)
                except AdobeAPIError as e:      # OCR still succeeded; keep its text
                    res.warnings.append(f"PDF Extract failed, using OCR text layer: {e}")
            res.ok = True
        except (AdobeAPIError, httpx.HTTPError, KeyError, ValueError) as e:
            res.ok = False
            res.error = redact_secrets(str(e))[:300]
        res.processing_time_ms = round((time.perf_counter() - t0) * 1000, 1)
        (out_dir / "adobe_result.json").write_text(json.dumps(res.to_dict(include_text=True), indent=2,
                                                              ensure_ascii=False))
        return res

    def _extract(self, asset_id: str, out_dir: Path, res: OCRResult) -> None:
        job = self.submit_and_poll("extractpdf", {"assetID": asset_id, "elementsToExtract": ["text", "tables"]}, res)
        content = job.get("content") or {}
        uri = content.get("downloadUri") or (job.get("asset") or {}).get("downloadUri")
        if not uri:
            raise AdobeAPIError("extract_download", None, "no structured-data download URI")
        path = self.download(uri, out_dir / "adobe_extract.json", res, "extract_download")
        res.artifacts["extract_json"] = str(path)
        data = json.loads(path.read_text())
        parsed = parse_extract(data)
        if parsed["text"].strip():
            res.text = parsed["text"]
            res.text_source = "extract_reading_order"
            res.blocks = parsed["blocks"]
        res.tables = parsed["tables"]


_TABLE_RE = re.compile(r"/Table(?:\[(\d+)\])?/TR(?:\[(\d+)\])?/T[HD](?:\[(\d+)\])?")


def parse_extract(data: dict) -> dict:
    """Turn Adobe structuredData.json into reading-order text, blocks and table cells."""
    blocks, lines = [], []
    tables: dict[int, dict[int, dict[int, list[str]]]] = {}
    for el in data.get("elements", []):
        text = (el.get("Text") or "").strip()
        if not text:
            continue
        path = el.get("Path", "")
        blocks.append({"page": el.get("Page", 0) + 1, "bbox": el.get("Bounds"), "text": text, "path": path})
        lines.append(text)
        m = _TABLE_RE.search(path)
        if m:
            t, r, c = (int(g) if g else 1 for g in m.groups())
            tables.setdefault(t, {}).setdefault(r, {}).setdefault(c, []).append(text)
    table_rows = []
    for t in sorted(tables):
        rows = []
        for r in sorted(tables[t]):
            cells = tables[t][r]
            rows.append([" ".join(cells[c]) for c in sorted(cells)])
        table_rows.append(rows)
    return {"text": "\n".join(lines), "blocks": blocks, "tables": table_rows}
