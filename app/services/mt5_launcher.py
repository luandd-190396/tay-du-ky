from __future__ import annotations

import subprocess
from pathlib import Path

from app.i18n import tr


class MT5LauncherError(Exception):
    """Raised when MT5 cannot be launched."""


class MT5LauncherService:
    VALID_EXECUTABLES = {"terminal.exe", "terminal64.exe"}

    def validate_terminal_path(self, terminal_path: str) -> Path:
        candidate = Path(terminal_path).expanduser()
        if not terminal_path.strip():
            raise MT5LauncherError(tr("mt5.choose_terminal"))
        if candidate.name.lower() not in self.VALID_EXECUTABLES:
            raise MT5LauncherError(tr("mt5.choose_correct_terminal"))
        if not candidate.exists():
            raise MT5LauncherError(tr("mt5.file_not_found", path=candidate))
        if not candidate.is_file():
            raise MT5LauncherError(tr("mt5.invalid_file"))
        return candidate

    def launch_minimized(self, terminal_path: str) -> Path:
        candidate = self.validate_terminal_path(terminal_path)

        startup_info = subprocess.STARTUPINFO()
        startup_info.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        startup_info.wShowWindow = 2  # SW_SHOWMINIMIZED

        try:
            subprocess.Popen(
                [str(candidate)],
                cwd=str(candidate.parent),
                startupinfo=startup_info,
            )
        except OSError as exc:
            raise MT5LauncherError(tr("mt5.open_failed", error=exc)) from exc

        return candidate
