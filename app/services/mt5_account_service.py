from __future__ import annotations

import sqlite3
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from uuid import uuid4


@dataclass(frozen=True)
class MT5AccountConfig:
    account_key: str
    display_name: str
    terminal_path: str
    default_lot: float
    is_active: bool
    auto_trade_enabled: bool
    updated_at: str


class MT5AccountService:
    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._initialize()

    def list_accounts(self) -> list[MT5AccountConfig]:
        with closing(self._connect()) as connection:
            rows = connection.execute(
                """
                SELECT account_key, display_name, terminal_path, default_lot, is_active, auto_trade_enabled, updated_at
                FROM mt5_accounts
                ORDER BY is_active DESC, updated_at DESC, display_name COLLATE NOCASE ASC
                """
            ).fetchall()
        return [self._row_to_config(row) for row in rows]

    def get_account(self, account_key: str) -> MT5AccountConfig | None:
        account_key = str(account_key or "").strip()
        if not account_key:
            return None

        with closing(self._connect()) as connection:
            row = connection.execute(
                """
                SELECT account_key, display_name, terminal_path, default_lot, is_active, auto_trade_enabled, updated_at
                FROM mt5_accounts
                WHERE account_key = ?
                """,
                (account_key,),
            ).fetchone()
        return self._row_to_config(row) if row is not None else None

    def get_active_account(self) -> MT5AccountConfig | None:
        with closing(self._connect()) as connection:
            row = connection.execute(
                """
                SELECT account_key, display_name, terminal_path, default_lot, is_active, auto_trade_enabled, updated_at
                FROM mt5_accounts
                WHERE is_active = 1
                ORDER BY updated_at DESC
                LIMIT 1
                """
            ).fetchone()
        return self._row_to_config(row) if row is not None else None

    def upsert_account(
        self,
        display_name: str,
        terminal_path: str,
        default_lot: float,
        account_key: str | None = None,
        set_active: bool = False,
    ) -> MT5AccountConfig:
        normalized_path = str(Path(terminal_path).expanduser())
        normalized_name = str(display_name or "").strip() or Path(normalized_path).parent.name or Path(normalized_path).stem or "MT5"
        normalized_lot = self._normalize_lot(default_lot)
        existing = self.get_account_by_path(normalized_path)
        if existing is not None and not account_key:
            account_key = existing.account_key

        now = datetime.now().astimezone().isoformat(timespec="seconds")
        account_key = str(account_key or uuid4().hex).strip()

        with closing(self._connect()) as connection:
            connection.execute(
                """
                INSERT INTO mt5_accounts(account_key, display_name, terminal_path, default_lot, is_active, updated_at)
                VALUES(?, ?, ?, ?, ?, ?)
                ON CONFLICT(account_key) DO UPDATE SET
                    display_name = excluded.display_name,
                    terminal_path = excluded.terminal_path,
                    default_lot = excluded.default_lot,
                    updated_at = excluded.updated_at
                """,
                (account_key, normalized_name, normalized_path, normalized_lot, 1 if set_active else 0, now),
            )
            if set_active:
                connection.execute(
                    "UPDATE mt5_accounts SET is_active = CASE WHEN account_key = ? THEN 1 ELSE 0 END",
                    (account_key,),
                )
            connection.commit()
        return self.get_account(account_key) or MT5AccountConfig(
            account_key,
            normalized_name,
            normalized_path,
            normalized_lot,
            set_active,
            False,
            now,
        )

    def list_auto_trade_accounts(self) -> list[MT5AccountConfig]:
        return [account for account in self.list_accounts() if account.auto_trade_enabled]

    def set_auto_trade_enabled(self, account_key: str, enabled: bool) -> MT5AccountConfig | None:
        target = self.get_account(account_key)
        if target is None:
            return None

        now = datetime.now().astimezone().isoformat(timespec="seconds")
        with closing(self._connect()) as connection:
            connection.execute(
                "UPDATE mt5_accounts SET auto_trade_enabled = ?, updated_at = ? WHERE account_key = ?",
                (1 if enabled else 0, now, account_key),
            )
            connection.commit()
        return self.get_account(account_key)

    def set_active(self, account_key: str) -> MT5AccountConfig | None:
        target = self.get_account(account_key)
        if target is None:
            return None

        with closing(self._connect()) as connection:
            connection.execute(
                "UPDATE mt5_accounts SET is_active = CASE WHEN account_key = ? THEN 1 ELSE 0 END",
                (account_key,),
            )
            connection.commit()
        return self.get_account(account_key)

    def delete_account(self, account_key: str) -> MT5AccountConfig | None:
        target = self.get_account(account_key)
        if target is None:
            return None

        with closing(self._connect()) as connection:
            connection.execute("DELETE FROM mt5_accounts WHERE account_key = ?", (account_key,))
            connection.commit()

        if target.is_active:
            remaining = self.list_accounts()
            if remaining:
                self.set_active(remaining[0].account_key)
        return target

    def ensure_legacy_account(
        self,
        terminal_path: str,
        preferred_name: str | None = None,
        default_lot: float = 0.01,
        set_active: bool = False,
    ) -> MT5AccountConfig | None:
        normalized_path = str(Path(terminal_path or "").expanduser()).strip()
        if not normalized_path:
            return None

        existing = self.get_account_by_path(normalized_path)
        if existing is not None:
            if set_active and not existing.is_active:
                return self.set_active(existing.account_key)
            return existing

        display_name = str(preferred_name or "").strip() or Path(normalized_path).parent.name or Path(normalized_path).stem or "MT5"
        return self.upsert_account(
            display_name=display_name,
            terminal_path=normalized_path,
            default_lot=default_lot,
            set_active=set_active,
        )

    def get_account_by_path(self, terminal_path: str) -> MT5AccountConfig | None:
        normalized_path = str(Path(terminal_path or "").expanduser()).strip()
        if not normalized_path:
            return None

        with closing(self._connect()) as connection:
            row = connection.execute(
                """
                SELECT account_key, display_name, terminal_path, default_lot, is_active, auto_trade_enabled, updated_at
                FROM mt5_accounts
                WHERE lower(terminal_path) = lower(?)
                LIMIT 1
                """,
                (normalized_path,),
            ).fetchone()
        return self._row_to_config(row) if row is not None else None

    def _initialize(self) -> None:
        with closing(self._connect()) as connection:
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS mt5_accounts (
                    account_key TEXT PRIMARY KEY,
                    display_name TEXT NOT NULL,
                    terminal_path TEXT NOT NULL,
                    default_lot REAL NOT NULL DEFAULT 0.01,
                    is_active INTEGER NOT NULL DEFAULT 0,
                    auto_trade_enabled INTEGER NOT NULL DEFAULT 0,
                    updated_at TEXT NOT NULL
                )
                """
            )
            columns = {
                str(row["name"])
                for row in connection.execute("PRAGMA table_info(mt5_accounts)").fetchall()
            }
            if "auto_trade_enabled" not in columns:
                connection.execute(
                    "ALTER TABLE mt5_accounts ADD COLUMN auto_trade_enabled INTEGER NOT NULL DEFAULT 0"
                )
            if "default_lot" not in columns:
                connection.execute(
                    "ALTER TABLE mt5_accounts ADD COLUMN default_lot REAL NOT NULL DEFAULT 0.01"
                )
            connection.execute(
                "CREATE UNIQUE INDEX IF NOT EXISTS idx_mt5_accounts_terminal_path ON mt5_accounts(lower(terminal_path))"
            )
            connection.commit()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.db_path)
        connection.row_factory = sqlite3.Row
        return connection

    @staticmethod
    def _row_to_config(row: sqlite3.Row) -> MT5AccountConfig:
        return MT5AccountConfig(
            account_key=str(row["account_key"]),
            display_name=str(row["display_name"]),
            terminal_path=str(row["terminal_path"]),
            default_lot=float(row["default_lot"]),
            is_active=bool(row["is_active"]),
            auto_trade_enabled=bool(row["auto_trade_enabled"]),
            updated_at=str(row["updated_at"]),
        )

    @staticmethod
    def _normalize_lot(value: float) -> float:
        try:
            lot = float(value)
        except (TypeError, ValueError):
            lot = 0.01
        return lot if lot > 0 else 0.01
