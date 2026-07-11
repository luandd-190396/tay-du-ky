from __future__ import annotations

import subprocess
from pathlib import Path
from time import monotonic, sleep

from app.i18n import tr


class MT5LauncherError(Exception):
    """Raised when MT5 cannot be launched."""


class MT5LauncherService:
    VALID_EXECUTABLES = {"terminal.exe", "terminal64.exe"}
    READY_TIMEOUT_SECONDS = 30
    READY_POLL_SECONDS = 0.4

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

        self._wait_until_account_ready(candidate)
        return candidate

    def _wait_until_account_ready(self, terminal_path: Path) -> None:
        try:
            import MetaTrader5 as mt5
        except ImportError:
            # Launching still works without the Python package; dashboard will
            # report the missing integration separately.
            sleep(1.5)
            return

        deadline = monotonic() + self.READY_TIMEOUT_SECONDS
        initialized = False
        last_error: object = ""
        try:
            while monotonic() < deadline:
                if not initialized:
                    initialized = bool(mt5.initialize(path=str(terminal_path)))
                    if not initialized:
                        last_error = mt5.last_error()
                if initialized and mt5.account_info() is not None:
                    return
                sleep(self.READY_POLL_SECONDS)
        finally:
            if initialized:
                mt5.shutdown()

        if initialized:
            raise MT5LauncherError(tr("mt5.account_login_required"))
        raise MT5LauncherError(tr("mt5.ready_timeout", error=last_error or "timeout"))
