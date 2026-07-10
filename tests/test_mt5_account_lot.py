import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from app.services.mt5_account_service import MT5AccountService


class MT5AccountLotTests(unittest.TestCase):
    def test_account_saves_default_lot(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            service = MT5AccountService(Path(temp_dir) / "mt5_accounts.db")

            account = service.upsert_account(
                display_name="Demo",
                terminal_path="D:/MT5/terminal64.exe",
                default_lot=0.03,
                set_active=True,
            )

            self.assertEqual(account.default_lot, 0.03)
            self.assertEqual(service.get_active_account().default_lot, 0.03)

    def test_legacy_account_table_gets_default_lot_column(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            db_path = Path(temp_dir) / "mt5_accounts.db"
            with closing(sqlite3.connect(db_path)) as connection:
                connection.execute(
                    """
                    CREATE TABLE mt5_accounts (
                        account_key TEXT PRIMARY KEY,
                        display_name TEXT NOT NULL,
                        terminal_path TEXT NOT NULL,
                        is_active INTEGER NOT NULL DEFAULT 0,
                        auto_trade_enabled INTEGER NOT NULL DEFAULT 0,
                        updated_at TEXT NOT NULL
                    )
                    """
                )
                connection.execute(
                    """
                    INSERT INTO mt5_accounts(account_key, display_name, terminal_path, is_active, auto_trade_enabled, updated_at)
                    VALUES(?, ?, ?, ?, ?, ?)
                    """,
                    ("a1", "Legacy", "D:/MT5/terminal64.exe", 1, 1, "2026-07-10T00:00:00+07:00"),
                )
                connection.commit()

            service = MT5AccountService(db_path)
            account = service.get_account("a1")

            self.assertIsNotNone(account)
            self.assertEqual(account.default_lot, 0.01)


if __name__ == "__main__":
    unittest.main()
