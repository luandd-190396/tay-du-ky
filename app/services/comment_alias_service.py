from __future__ import annotations

import sqlite3
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from uuid import uuid4


MAX_MT5_COMMENT_LENGTH = 31
MT5_COMMENT_PREFIX = "TDK-"


@dataclass(frozen=True)
class CommentAlias:
    original_comment: str
    mt5_comment: str
    created_at: str


class CommentAliasService:
    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self._initialize()

    def get_or_create_alias(self, original_comment: str) -> CommentAlias:
        normalized_comment = self._normalize_comment(original_comment)
        if not normalized_comment:
            raise ValueError("original_comment is required")

        existing = self.find_alias(normalized_comment)
        if existing is not None:
            return existing

        created_at = datetime.now().astimezone().isoformat(timespec="seconds")
        while True:
            mt5_comment = self._generate_unique_alias()
            with closing(self._connect()) as connection:
                connection.execute(
                    """
                    INSERT OR IGNORE INTO comment_aliases(original_comment, mt5_comment, created_at)
                    VALUES(?, ?, ?)
                    """,
                    (normalized_comment, mt5_comment, created_at),
                )
                connection.commit()

            # Another MT5 worker may have inserted this comment first.
            alias = self.find_alias(normalized_comment)
            if alias is not None:
                return alias

    def find_alias(self, original_comment: str) -> CommentAlias | None:
        normalized_comment = self._normalize_comment(original_comment)
        if not normalized_comment:
            return None

        with closing(self._connect()) as connection:
            row = connection.execute(
                """
                SELECT original_comment, mt5_comment, created_at
                FROM comment_aliases
                WHERE original_comment = ?
                """,
                (normalized_comment,),
            ).fetchone()
        if row is None:
            return None
        return CommentAlias(str(row[0]), str(row[1]), str(row[2]))

    def _generate_unique_alias(self) -> str:
        while True:
            candidate = f"{MT5_COMMENT_PREFIX}{uuid4().hex[:12]}"
            with closing(self._connect()) as connection:
                exists = connection.execute(
                    "SELECT 1 FROM comment_aliases WHERE mt5_comment = ?",
                    (candidate,),
                ).fetchone()
            if exists is None:
                return candidate

    def _initialize(self) -> None:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        with closing(self._connect()) as connection:
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS comment_aliases (
                    original_comment TEXT PRIMARY KEY,
                    mt5_comment TEXT NOT NULL UNIQUE,
                    created_at TEXT NOT NULL
                )
                """
            )
            connection.commit()

    def _connect(self) -> sqlite3.Connection:
        return sqlite3.connect(self.db_path)

    @staticmethod
    def _normalize_comment(comment: str) -> str:
        return (comment or "").strip()
