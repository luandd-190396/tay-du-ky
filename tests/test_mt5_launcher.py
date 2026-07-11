from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from app.services.mt5_launcher import MT5LauncherService


class MT5LauncherTests(unittest.TestCase):
    def test_launcher_waits_for_logged_in_account(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            terminal_path = Path(directory) / "terminal64.exe"
            terminal_path.write_bytes(b"")
            fake_mt5 = SimpleNamespace(
                initialize=Mock(return_value=True),
                account_info=Mock(return_value=object()),
                last_error=Mock(return_value=(0, "ok")),
                shutdown=Mock(),
            )

            with patch.dict(sys.modules, {"MetaTrader5": fake_mt5}), patch(
                "app.services.mt5_launcher.subprocess.Popen"
            ) as popen:
                result = MT5LauncherService().launch_minimized(str(terminal_path))

            self.assertEqual(result, terminal_path)
            popen.assert_called_once()
            fake_mt5.initialize.assert_called_once_with(path=str(terminal_path))
            fake_mt5.account_info.assert_called_once()
            fake_mt5.shutdown.assert_called_once()


if __name__ == "__main__":
    unittest.main()
