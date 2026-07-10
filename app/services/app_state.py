from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class AppState:
    telegram_phone: str = ""
    mt5_terminal_path: str = ""
    mt5_default_lot: float = 0.0
    selected_mt5_account_key: str = ""
    language: str = "vi"


class AppStateService:
    def __init__(self, state_path: Path) -> None:
        self.state_path = state_path

    def load(self) -> AppState:
        if not self.state_path.exists():
            return AppState()

        try:
            data = json.loads(self.state_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return AppState()

        return AppState(
            telegram_phone=str(data.get("telegram_phone", "")).strip(),
            mt5_terminal_path=str(data.get("mt5_terminal_path", "")).strip(),
            mt5_default_lot=_read_float(data.get("mt5_default_lot", 0.0), 0.0),
            selected_mt5_account_key=str(data.get("selected_mt5_account_key", "")).strip(),
            language=str(data.get("language", "vi")).strip() or "vi",
        )

    def save(self, state: AppState) -> None:
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "telegram_phone": state.telegram_phone,
            "mt5_terminal_path": state.mt5_terminal_path,
            "mt5_default_lot": state.mt5_default_lot,
            "selected_mt5_account_key": state.selected_mt5_account_key,
            "language": state.language,
        }
        self.state_path.write_text(json.dumps(payload, ensure_ascii=True, indent=2), encoding="utf-8")


def _read_float(value: object, default: float) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default
