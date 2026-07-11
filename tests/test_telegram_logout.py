from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from app.services.telegram_auth import TelegramAuthService


class TelegramLogoutTests(unittest.TestCase):
    def test_delete_local_session_only_removes_selected_phone(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            sessions_dir = Path(directory)
            runtime_dir = sessions_dir / "runtime"
            runtime_dir.mkdir()

            selected_files = [
                sessions_dir / "plus_84349113898.session",
                sessions_dir / "84349113898.session",
                sessions_dir / "plus_84349113898.session-wal",
                runtime_dir / "plus_84349113898_runtime_12_abcd.session",
                runtime_dir / "plus_84349113898_dialogs_12_efgh.session-journal",
            ]
            other_session = sessions_dir / "plus_84999999999.session"
            for path in [*selected_files, other_session]:
                path.write_bytes(b"session")

            deleted = TelegramAuthService.delete_local_session(sessions_dir, "+84349113898")

            self.assertEqual(deleted, len(selected_files))
            self.assertTrue(all(not path.exists() for path in selected_files))
            self.assertTrue(other_session.exists())


if __name__ == "__main__":
    unittest.main()
