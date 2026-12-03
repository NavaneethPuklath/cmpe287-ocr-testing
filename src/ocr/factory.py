"""Choose the OCR provider: Adobe when configured, else local Tesseract, else an explicitly labelled mock."""
from __future__ import annotations

from ..config import Settings, adobe_credentials_present, missing_adobe_env_vars
from . import tesseract
from .adobe import AdobeOCRProvider
from .base import OCRProvider
from .mock import MockOCRProvider, TranscriptResolver


class ProviderConfigError(RuntimeError):
    pass


def resolve_mode(settings: Settings, requested: str | None = None) -> str:
    choice = (requested or settings.ocr_provider or "auto").lower()
    if choice == "auto":
        # real OCR first: Adobe when configured, else local Tesseract, else the labelled mock
        if adobe_credentials_present():
            return "adobe"
        return "tesseract" if tesseract.available() else "mock"
    if choice == "tesseract" and not tesseract.available():
        raise ProviderConfigError("Tesseract requested but not installed (brew install tesseract)")
    if choice == "adobe" and not adobe_credentials_present():
        raise ProviderConfigError("Adobe mode requested but credentials are missing: "
                                  + ", ".join(missing_adobe_env_vars()))
    if choice not in ("adobe", "mock", "tesseract"):
        raise ProviderConfigError(f"unknown OCR provider '{choice}'")
    return choice


def get_provider(settings: Settings, resolver: TranscriptResolver, requested: str | None = None) -> OCRProvider:
    mode = resolve_mode(settings, requested)
    if mode == "adobe":
        return AdobeOCRProvider(settings.adobe, settings.ocr.get("adobe_locale", {}))
    if mode == "tesseract":
        return tesseract.TesseractOCRProvider()
    return MockOCRProvider(resolver, settings.mock)
