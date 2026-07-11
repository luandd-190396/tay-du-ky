from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from app.config import settings


class EmbeddedConfigTests(unittest.TestCase):
    def setUp(self) -> None:
        self.project_root = Path(__file__).resolve().parents[1]
        self.embedded_path = self.project_root / "app" / "config" / "embedded_config.py"
        self.had_existing = self.embedded_path.exists()
        self.existing_content = self.embedded_path.read_text(encoding="utf-8") if self.had_existing else ""

    def tearDown(self) -> None:
        if self.had_existing:
            self.embedded_path.write_text(self.existing_content, encoding="utf-8")
        elif self.embedded_path.exists():
            self.embedded_path.unlink()

    def test_frozen_loads_embedded_env_and_google_info(self) -> None:
        self.embedded_path.write_text(
            """
from __future__ import annotations

EMBEDDED_ENV = {
    "TELEGRAM_API_ID": "12345",
    "TELEGRAM_API_HASH": "hash-value",
    "GOOGLE_SHEET_ID": "sheet-1",
}
EMBEDDED_GOOGLE_SERVICE_ACCOUNT = {
    "type": "service_account",
    "project_id": "demo",
    "private_key_id": "key-id",
    "private_key": "-----BEGIN PRIVATE KEY-----\\nabc\\n-----END PRIVATE KEY-----\\n",
    "client_email": "demo@demo.iam.gserviceaccount.com",
    "client_id": "1",
}
""".strip()
            + "\n",
            encoding="utf-8",
        )

        with tempfile.TemporaryDirectory() as directory:
            base_dir = Path(directory)
            executable = base_dir / "TayDuKy.exe"
            resource_dir = base_dir / "_internal"
            resource_dir.mkdir()
            (resource_dir / "images").mkdir()

            env_before = dict(os.environ)
            try:
                with patch.object(settings.sys, "frozen", True, create=True), patch.object(
                    settings.sys, "executable", str(executable)
                ), patch.object(settings.sys, "_MEIPASS", str(resource_dir), create=True):
                    loaded = settings.AppSettings.load()
            finally:
                os.environ.clear()
                os.environ.update(env_before)

            self.assertEqual(loaded.telegram_api_id, "12345")
            self.assertEqual(loaded.telegram_api_hash, "hash-value")
            self.assertEqual(loaded.google_sheet_id, "sheet-1")
            self.assertIsNotNone(loaded.google_service_account_info)
            self.assertEqual(
                loaded.google_service_account_info["client_email"],
                "demo@demo.iam.gserviceaccount.com",
            )


if __name__ == "__main__":
    unittest.main()
