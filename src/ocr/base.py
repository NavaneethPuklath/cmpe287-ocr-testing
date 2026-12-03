"""OCR provider interface."""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import asdict, dataclass, field


@dataclass
class OCRResult:
    provider: str                     # "adobe" | "mock"
    mode: str                         # "ADOBE" | "MOCK_MODE"
    ok: bool
    text: str = ""
    text_source: str = ""             # e.g. "extract_reading_order", "ocr_pdf_text_layer", "mock_simulation"
    blocks: list[dict] = field(default_factory=list)       # {page, bbox, text, path?}
    tables: list[list[list[str]]] = field(default_factory=list)
    page_count: int = 0
    processing_time_ms: float = 0.0
    language_requested: str = ""
    locale_used: str = ""
    api_status: list[dict] = field(default_factory=list)   # [{step, http_status, ok}]
    warnings: list[str] = field(default_factory=list)
    error: str | None = None
    artifacts: dict = field(default_factory=dict)          # local paths of OCR pdf / extract json
    details: dict = field(default_factory=dict)            # provider-specific (e.g. mock noise model)

    def to_dict(self, include_text: bool = False) -> dict:
        d = asdict(self)
        if not include_text:
            d.pop("text", None)
            d["blocks"] = len(self.blocks)
            d["tables"] = len(self.tables)
        d.pop("artifacts", None)      # never expose server paths
        return d


class OCRProvider(ABC):
    name = "base"
    mode = "UNKNOWN"

    @abstractmethod
    def process_document(self, file_path: str, language: str, work_dir: str | None = None) -> OCRResult:
        """Run OCR on a PDF and return recognised text plus structure."""
