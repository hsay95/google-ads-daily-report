"""Centralised config loading from .env + google-ads.yaml."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent
load_dotenv(ROOT / ".env")

YAML_PATH = ROOT / "google-ads.yaml"


def _env_list(key: str) -> list[str]:
    raw = os.getenv(key, "").strip()
    if not raw:
        return []
    return [x.strip() for x in raw.split(",") if x.strip()]


def _env(key: str, default: str = "") -> str:
    return os.getenv(key, default).strip()


@dataclass
class Config:
    manager_id: str = _env("GOOGLE_ADS_MANAGER_ID")
    allowlist: list[str] = field(default_factory=lambda: _env_list("GOOGLE_ADS_ACCOUNT_ALLOWLIST"))
    access_level: str = _env("GOOGLE_ADS_ACCESS_LEVEL", "standard").lower()

    gmail_user: str = _env("GMAIL_USER")
    gmail_app_password: str = _env("GMAIL_APP_PASSWORD").replace(" ", "")
    recipients: list[str] = field(default_factory=lambda: _env_list("EMAIL_RECIPIENTS"))
    email_from_name: str = _env("EMAIL_FROM_NAME", "Google Ads Daily Report")

    yaml_path: Path = YAML_PATH
    logs_dir: Path = ROOT / "logs"
    output_dir: Path = ROOT / "output"
    charts_dir: Path = ROOT / "charts"

    def ensure_dirs(self) -> None:
        for d in (self.logs_dir, self.output_dir, self.charts_dir):
            d.mkdir(parents=True, exist_ok=True)


CFG = Config()
