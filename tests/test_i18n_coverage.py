from __future__ import annotations

import re
import unittest
from pathlib import Path

from app.i18n import TRANSLATIONS, set_language, tr

ROOT = Path(__file__).resolve().parents[1] / "app"
KEY_RE = re.compile(r"""(?:tr|_t|localize_text)\(\s*["']([a-zA-Z0-9_.]+)["']""")


def _collect_used_keys() -> set[str]:
    used: set[str] = set()
    for py in ROOT.rglob("*.py"):
        if py.name == "i18n.py":
            continue
        used.update(KEY_RE.findall(py.read_text(encoding="utf-8")))
    return used


class I18nCoverageTests(unittest.TestCase):
    def test_all_used_keys_exist_in_both_languages(self) -> None:
        used = _collect_used_keys()
        vi = set(TRANSLATIONS["vi"])
        en = set(TRANSLATIONS["en"])
        missing_vi = sorted(used - vi)
        missing_en = sorted(used - en)
        self.assertEqual(missing_vi, [], f"Missing Vietnamese keys: {missing_vi}")
        self.assertEqual(missing_en, [], f"Missing English keys: {missing_en}")

    def test_translation_catalogs_have_matching_keys(self) -> None:
        vi = set(TRANSLATIONS["vi"])
        en = set(TRANSLATIONS["en"])
        only_vi = sorted(vi - en)
        only_en = sorted(en - vi)
        self.assertEqual(only_vi, [], f"Keys only in Vietnamese catalog: {only_vi}")
        self.assertEqual(only_en, [], f"Keys only in English catalog: {only_en}")

    def test_auto_trade_toggle_messages_are_translated(self) -> None:
        set_language("vi")
        self.assertNotEqual(
            tr("dashboard.mt5_accounts_auto_trade_enabled", account="Demo"),
            "dashboard.mt5_accounts_auto_trade_enabled",
        )
        set_language("en")
        self.assertNotEqual(
            tr("dashboard.mt5_accounts_auto_trade_disabled", account="Demo"),
            "dashboard.mt5_accounts_auto_trade_disabled",
        )


if __name__ == "__main__":
    unittest.main()
