from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Optional


def _load_env_file(env_path: Path) -> None:
    if not env_path.exists():
        return

    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue

        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip()

        if not key or key.startswith("export "):
            continue

        if value and value[0] in {"'", '"'} and value[-1:] == value[0]:
            value = value[1:-1]

        os.environ.setdefault(key, value)


def _read_int(name: str, default: Optional[int] = None) -> Optional[int]:
    raw = os.getenv(name, "").strip()
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError:
        return default


def _read_float(name: str, default: float) -> float:
    raw = os.getenv(name, "").strip()
    if not raw:
        return default
    try:
        return float(raw)
    except ValueError:
        return default


@dataclass(frozen=True)
class AppSettings:
    base_dir: Path
    images_dir: Path
    app_version: str
    data_dir: Path
    sessions_dir: Path
    app_state_path: Path
    mt5_accounts_db_path: Path
    symbol_mapping_db_path: Path
    comment_alias_db_path: Path
    telegram_source_db_path: Path
    logs_dir: Path
    credentials_dir: Path
    flash_image_path: Path
    flash_loading_image_path: Path
    background_image_path: Path
    logo_image_path: Path
    telegram_api_id: str
    telegram_api_hash: str
    google_service_account_file: str
    google_sheet_id: str
    google_worksheet_name: str
    telegram_channel_id: Optional[int]
    telegram_topic_id: Optional[int]
    mt5_default_lot: float
    mt5_magic_number: int
    mt5_deviation: int
    license_remote_check_seconds: int

    @classmethod
    def load(cls) -> "AppSettings":
        base_dir = Path(__file__).resolve().parents[2]
        env_path = base_dir / ".env"
        _load_env_file(env_path)

        images_dir = base_dir / "images"
        data_dir = base_dir / "data"
        sessions_dir = data_dir / "sessions"
        logs_dir = data_dir / "logs"
        credentials_dir = base_dir / "credentials"

        sessions_dir.mkdir(parents=True, exist_ok=True)
        logs_dir.mkdir(parents=True, exist_ok=True)
        credentials_dir.mkdir(parents=True, exist_ok=True)

        return cls(
            base_dir=base_dir,
            images_dir=images_dir,
            app_version=os.getenv("VERSION", "v1.0.0").strip() or "v1.0.0",
            data_dir=data_dir,
            sessions_dir=sessions_dir,
            app_state_path=data_dir / "app_state.json",
            mt5_accounts_db_path=data_dir / "mt5_accounts.db",
            symbol_mapping_db_path=data_dir / "symbol_mappings.db",
            comment_alias_db_path=data_dir / "comment_aliases.db",
            telegram_source_db_path=data_dir / "telegram_sources.db",
            logs_dir=logs_dir,
            credentials_dir=credentials_dir,
            flash_image_path=images_dir / "flash.png",
            flash_loading_image_path=images_dir / "flash-loading.png",
            background_image_path=images_dir / "background-login.png",
            logo_image_path=images_dir / "logo.png",
            telegram_api_id=os.getenv("TELEGRAM_API_ID", "").strip(),
            telegram_api_hash=os.getenv("TELEGRAM_API_HASH", "").strip(),
            google_service_account_file=os.getenv("GOOGLE_SERVICE_ACCOUNT_FILE", "").strip(),
            google_sheet_id=os.getenv("GOOGLE_SHEET_ID", "").strip(),
            google_worksheet_name=os.getenv("GOOGLE_WORKSHEET_NAME", "Accounts").strip() or "Accounts",
            telegram_channel_id=_read_int("CHANNEL_ID"),
            telegram_topic_id=_read_int("TOPIC_ID"),
            mt5_default_lot=_read_float("MT5_DEFAULT_LOT", 0.01),
            mt5_magic_number=_read_int("MT5_MAGIC_NUMBER", 20260710) or 20260710,
            mt5_deviation=_read_int("MT5_DEVIATION", 20) or 20,
            license_remote_check_seconds=_read_int("LICENSE_REMOTE_CHECK_SECONDS", 300) or 300,
        )

    @property
    def resolved_google_service_account_path(self) -> Optional[Path]:
        if not self.google_service_account_file:
            return None

        file_path = Path(self.google_service_account_file)
        if not file_path.is_absolute():
            file_path = self.base_dir / file_path
        return file_path
