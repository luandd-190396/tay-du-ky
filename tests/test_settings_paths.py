from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from app.config import settings


class SettingsPathTests(unittest.TestCase):
    def test_frozen_runtime_uses_executable_directory(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            executable = Path(directory) / "TayDuKy.exe"
            with patch.object(settings.sys, "frozen", True, create=True), patch.object(
                settings.sys, "executable", str(executable)
            ):
                self.assertEqual(settings._runtime_base_dir(), executable.parent)

    def test_bundled_resources_use_meipass_directory(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            runtime_dir = Path(directory) / "runtime"
            resource_dir = Path(directory) / "_internal"
            with patch.object(settings.sys, "_MEIPASS", str(resource_dir), create=True):
                self.assertEqual(settings._resource_base_dir(runtime_dir), resource_dir.resolve())


if __name__ == "__main__":
    unittest.main()
