from __future__ import annotations

from datetime import datetime
from pathlib import Path

from app.services.signal_models import RuntimeLogEvent


class RuntimeLogFileService:
    def __init__(self, logs_dir: Path) -> None:
        self.logs_dir = logs_dir
        self.logs_dir.mkdir(parents=True, exist_ok=True)

    def append(self, log_event: RuntimeLogEvent) -> Path:
        target_path = self._daily_log_path(log_event.timestamp)
        line = self._format_line(log_event)
        with target_path.open("a", encoding="utf-8") as handle:
            handle.write(line)
        return target_path

    def total_size_bytes(self) -> int:
        if not self.logs_dir.exists():
            return 0
        return sum(path.stat().st_size for path in self.logs_dir.glob("*.log") if path.is_file())

    def _daily_log_path(self, timestamp: datetime) -> Path:
        return self.logs_dir / f"{timestamp.strftime('%Y-%m-%d')}.log"

    @staticmethod
    def _format_line(log_event: RuntimeLogEvent) -> str:
        return f"[{log_event.timestamp.strftime('%Y-%m-%d %H:%M:%S')}] [{log_event.level.upper()}] {log_event.message}\n"
