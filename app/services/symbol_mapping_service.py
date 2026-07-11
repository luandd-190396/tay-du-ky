from __future__ import annotations

import sqlite3
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path


@dataclass(frozen=True)
class SymbolMapping:
    scope_key: str
    signal_symbol: str
    broker_symbol: str
    updated_at: str


class SymbolMappingService:
    USER_SCOPE = "user"

    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self._initialize()

    def list_mappings(self, scope_key: str) -> list[SymbolMapping]:
        normalized_scope = self._normalize_scope(scope_key)
        with closing(self._connect()) as connection:
            rows = connection.execute(
                """
                SELECT scope_key, COALESCE(NULLIF(signal_symbol_display, ''), signal_symbol), broker_symbol, updated_at
                FROM symbol_mappings
                WHERE scope_key = ?
                ORDER BY COALESCE(NULLIF(signal_symbol_display, ''), signal_symbol) COLLATE NOCASE ASC
                """,
                (normalized_scope,),
            ).fetchall()
        return [
            SymbolMapping(
                scope_key=str(row[0]),
                signal_symbol=str(row[1]),
                broker_symbol=str(row[2]),
                updated_at=str(row[3]),
            )
            for row in rows
        ]

    def list_all_mappings(self) -> list[SymbolMapping]:
        with closing(self._connect()) as connection:
            rows = connection.execute(
                """
                SELECT scope_key, COALESCE(NULLIF(signal_symbol_display, ''), signal_symbol), broker_symbol, updated_at
                FROM symbol_mappings
                ORDER BY scope_key COLLATE NOCASE ASC,
                         COALESCE(NULLIF(signal_symbol_display, ''), signal_symbol) COLLATE NOCASE ASC
                """
            ).fetchall()
        return [
            SymbolMapping(
                scope_key=str(row[0]),
                signal_symbol=str(row[1]),
                broker_symbol=str(row[2]),
                updated_at=str(row[3]),
            )
            for row in rows
        ]

    def upsert_mapping(self, scope_key: str, signal_symbol: str, broker_symbol: str) -> SymbolMapping:
        normalized_scope = self._normalize_scope(scope_key)
        display_signal = signal_symbol.strip()
        normalized_signal = self._normalize_symbol(signal_symbol)
        normalized_broker = broker_symbol.strip()
        if not normalized_signal:
            raise ValueError("signal_symbol is required")
        if not normalized_broker:
            raise ValueError("broker_symbol is required")

        updated_at = datetime.now().astimezone().isoformat(timespec="seconds")
        with closing(self._connect()) as connection:
            connection.execute(
                """
                INSERT INTO symbol_mappings(scope_key, signal_symbol, signal_symbol_display, broker_symbol, updated_at)
                VALUES(?, ?, ?, ?, ?)
                ON CONFLICT(scope_key, signal_symbol)
                DO UPDATE SET
                    signal_symbol_display=excluded.signal_symbol_display,
                    broker_symbol=excluded.broker_symbol,
                    updated_at=excluded.updated_at
                """,
                (normalized_scope, normalized_signal, display_signal, normalized_broker, updated_at),
            )
            connection.commit()
        return SymbolMapping(normalized_scope, display_signal, normalized_broker, updated_at)

    def resolve_target(self, scope_key: str, signal_symbol: str, canonical_symbol: str) -> str | None:
        normalized_scope = self._normalize_scope(scope_key)
        candidates = []
        direct = self._normalize_symbol(signal_symbol)
        canonical = self._normalize_symbol(canonical_symbol)
        if direct:
            candidates.append(direct)
        if canonical and canonical not in candidates:
            candidates.append(canonical)

        if not candidates:
            return None

        placeholders = ", ".join("?" for _ in candidates)
        query = (
            "SELECT signal_symbol, broker_symbol FROM symbol_mappings "
            f"WHERE scope_key = ? AND signal_symbol IN ({placeholders})"
        )
        with closing(self._connect()) as connection:
            rows = connection.execute(query, (normalized_scope, *candidates)).fetchall()

        mapping = {str(signal): str(broker) for signal, broker in rows}
        for candidate in candidates:
            broker_symbol = mapping.get(candidate)
            if broker_symbol:
                return broker_symbol
        return None

    def delete_mapping(self, scope_key: str, signal_symbol: str) -> None:
        normalized_scope = self._normalize_scope(scope_key)
        normalized_signal = self._normalize_symbol(signal_symbol)
        if not normalized_signal:
            return
        with closing(self._connect()) as connection:
            connection.execute(
                "DELETE FROM symbol_mappings WHERE scope_key = ? AND signal_symbol = ?",
                (normalized_scope, normalized_signal),
            )
            connection.commit()

    def _initialize(self) -> None:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        with closing(self._connect()) as connection:
            table_exists = connection.execute(
                "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'symbol_mappings'"
            ).fetchone()
            if table_exists is None:
                self._create_scoped_table(connection)
            else:
                columns = {
                    str(row[1])
                    for row in connection.execute("PRAGMA table_info(symbol_mappings)").fetchall()
                }
                if "scope_key" not in columns:
                    self._migrate_legacy_table(connection, columns)
                elif "signal_symbol_display" not in columns:
                    connection.execute("ALTER TABLE symbol_mappings ADD COLUMN signal_symbol_display TEXT")
            connection.execute(
                """
                UPDATE symbol_mappings
                SET signal_symbol_display = signal_symbol
                WHERE signal_symbol_display IS NULL OR TRIM(signal_symbol_display) = ''
                """
            )
            connection.execute(
                "CREATE INDEX IF NOT EXISTS idx_symbol_mappings_scope ON symbol_mappings(scope_key)"
            )
            connection.commit()

    @staticmethod
    def _create_scoped_table(connection: sqlite3.Connection) -> None:
        connection.execute(
            """
            CREATE TABLE symbol_mappings (
                scope_key TEXT NOT NULL,
                signal_symbol TEXT NOT NULL,
                signal_symbol_display TEXT,
                broker_symbol TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                PRIMARY KEY(scope_key, signal_symbol)
            )
            """
        )

    def _migrate_legacy_table(self, connection: sqlite3.Connection, columns: set[str]) -> None:
        connection.execute("ALTER TABLE symbol_mappings RENAME TO symbol_mappings_legacy")
        self._create_scoped_table(connection)
        display_expression = (
            "COALESCE(NULLIF(signal_symbol_display, ''), signal_symbol)"
            if "signal_symbol_display" in columns
            else "signal_symbol"
        )
        connection.execute(
            f"""
            INSERT INTO symbol_mappings(scope_key, signal_symbol, signal_symbol_display, broker_symbol, updated_at)
            SELECT ?, signal_symbol, {display_expression}, broker_symbol, updated_at
            FROM symbol_mappings_legacy
            """,
            (self.USER_SCOPE,),
        )
        connection.execute("DROP TABLE symbol_mappings_legacy")

    def _connect(self) -> sqlite3.Connection:
        return sqlite3.connect(self.db_path)

    @staticmethod
    def _normalize_symbol(symbol: str) -> str:
        return symbol.strip().upper()

    @staticmethod
    def _normalize_scope(scope_key: str) -> str:
        normalized = str(scope_key or "").strip().lower()
        if not normalized:
            raise ValueError("scope_key is required")
        return normalized

    @classmethod
    def account_scope(cls, account_key: str) -> str:
        normalized_key = str(account_key or "").strip().lower()
        if not normalized_key:
            raise ValueError("account_key is required")
        return f"mt5:{normalized_key}"
