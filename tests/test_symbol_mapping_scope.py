import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from app.services.symbol_mapping_service import SymbolMappingService


class SymbolMappingScopeTests(unittest.TestCase):
    def test_same_signal_symbol_can_map_differently_per_scope(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            service = SymbolMappingService(Path(temp_dir) / "symbol_mappings.db")
            admin_scope = SymbolMappingService.account_scope("account-1")

            service.upsert_mapping(SymbolMappingService.USER_SCOPE, "XAUUSDm", "XAUUSD.user")
            service.upsert_mapping(admin_scope, "XAUUSDm", "GOLD.c")

            self.assertEqual(
                service.resolve_target(SymbolMappingService.USER_SCOPE, "XAUUSDm", "XAUUSD"),
                "XAUUSD.user",
            )
            self.assertEqual(
                service.resolve_target(admin_scope, "XAUUSDm", "XAUUSD"),
                "GOLD.c",
            )

    def test_legacy_mapping_table_is_migrated_to_user_scope(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            db_path = Path(temp_dir) / "symbol_mappings.db"
            with closing(sqlite3.connect(db_path)) as connection:
                connection.execute(
                    """
                    CREATE TABLE symbol_mappings (
                        signal_symbol TEXT PRIMARY KEY,
                        signal_symbol_display TEXT,
                        broker_symbol TEXT NOT NULL,
                        updated_at TEXT NOT NULL
                    )
                    """
                )
                connection.execute(
                    """
                    INSERT INTO symbol_mappings(signal_symbol, signal_symbol_display, broker_symbol, updated_at)
                    VALUES(?, ?, ?, ?)
                    """,
                    ("XAUUSD", "XAUUSD", "XAUUSDm", "2026-07-10T00:00:00+07:00"),
                )
                connection.commit()

            service = SymbolMappingService(db_path)

            self.assertEqual(
                service.resolve_target(SymbolMappingService.USER_SCOPE, "XAUUSD", "XAUUSD"),
                "XAUUSDm",
            )
            self.assertIsNone(
                service.resolve_target(SymbolMappingService.account_scope("account-1"), "XAUUSD", "XAUUSD")
            )

    def test_delete_mapping_only_removes_selected_scope(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            service = SymbolMappingService(Path(temp_dir) / "symbol_mappings.db")
            first_scope = SymbolMappingService.account_scope("account-a")
            second_scope = SymbolMappingService.account_scope("account-b")
            service.upsert_mapping(first_scope, "XAUUSD", "XAUUSDm")
            service.upsert_mapping(second_scope, "XAUUSD", "GOLD.c")

            service.delete_mapping(first_scope, "XAUUSD")

            self.assertIsNone(service.resolve_target(first_scope, "XAUUSD", "XAUUSD"))
            self.assertEqual(service.resolve_target(second_scope, "XAUUSD", "XAUUSD"), "GOLD.c")

    def test_list_all_mappings_returns_every_account_scope(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            service = SymbolMappingService(Path(temp_dir) / "symbol_mappings.db")
            service.upsert_mapping(SymbolMappingService.account_scope("account-a"), "XAUUSD", "XAUUSDm")
            service.upsert_mapping(SymbolMappingService.account_scope("account-b"), "EURUSD", "EURUSD.c")

            mappings = service.list_all_mappings()

            self.assertEqual(len(mappings), 2)
            self.assertEqual(
                {mapping.scope_key for mapping in mappings},
                {"mt5:account-a", "mt5:account-b"},
            )


if __name__ == "__main__":
    unittest.main()
