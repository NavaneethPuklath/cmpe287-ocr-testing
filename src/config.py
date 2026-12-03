"""Configuration loading.

Settings come from ``config/settings.toml``; secrets come only from environment
variables (optionally loaded from a local ``.env`` file that is git-ignored).
"""
from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_SETTINGS = PROJECT_ROOT / "config" / "settings.toml"

ADOBE_ENV_VARS = ("ADOBE_CLIENT_ID", "ADOBE_CLIENT_SECRET", "ADOBE_ORGANIZATION_ID", "ADOBE_ACCOUNT_ID")
# Only these two are needed to obtain a PDF Services token; the other two are recorded
# for account bookkeeping and reported as warnings when missing.
ADOBE_REQUIRED_FOR_TOKEN = ("ADOBE_CLIENT_ID", "ADOBE_CLIENT_SECRET")


def _load_dotenv() -> None:
    env_file = PROJECT_ROOT / ".env"
    if not env_file.exists() or os.environ.get("OCRTEST_SKIP_DOTENV") == "1":   # tests must never see real keys
        return
    try:
        from dotenv import load_dotenv

        load_dotenv(env_file, override=False)
    except ImportError:  # minimal fallback parser
        for line in env_file.read_text().splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip())


@dataclass
class Settings:
    raw: dict[str, Any]
    root: Path = PROJECT_ROOT
    overrides: dict[str, Any] = field(default_factory=dict)

    def section(self, name: str) -> dict[str, Any]:
        return dict(self.raw.get(name, {}))

    # Paths -----------------------------------------------------------------
    def _path(self, key: str) -> Path:
        value = os.environ.get(f"OCRTEST_{key.upper()}") or self.raw["app"][key]
        p = Path(value)
        return p if p.is_absolute() else self.root / p

    @property
    def storage_dir(self) -> Path:
        return self._path("storage_dir")

    @property
    def data_dir(self) -> Path:
        return self._path("data_dir")

    @property
    def reports_dir(self) -> Path:
        return self._path("reports_dir")

    @property
    def db_path(self) -> Path:
        return self.storage_dir / "app.db"

    # Shortcuts ---------------------------------------------------------------
    @property
    def app(self) -> dict[str, Any]:
        return self.section("app")

    @property
    def matching(self) -> dict[str, Any]:
        return self.section("matching")

    @property
    def decision(self) -> dict[str, Any]:
        return self.section("decision")

    @property
    def ocr(self) -> dict[str, Any]:
        return self.section("ocr")

    @property
    def adobe(self) -> dict[str, Any]:
        cfg = self.section("adobe")
        env_url = os.environ.get("ADOBE_PDF_SERVICES_BASE_URL")
        if env_url:
            cfg["base_url"] = env_url
        return cfg

    @property
    def mock(self) -> dict[str, Any]:
        return self.section("mock")

    @property
    def ocr_provider(self) -> str:
        return (os.environ.get("OCR_PROVIDER") or self.ocr.get("provider", "auto")).lower()


def adobe_credentials_present() -> bool:
    return all(os.environ.get(k) for k in ADOBE_REQUIRED_FOR_TOKEN)


def missing_adobe_env_vars() -> list[str]:
    return [k for k in ADOBE_ENV_VARS if not os.environ.get(k)]


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    _load_dotenv()
    path = Path(os.environ.get("OCRTEST_SETTINGS", DEFAULT_SETTINGS))
    with open(path, "rb") as fh:
        raw = tomllib.load(fh)
    return Settings(raw=raw)


def reset_settings_cache() -> None:
    get_settings.cache_clear()
