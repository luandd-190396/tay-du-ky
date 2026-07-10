from __future__ import annotations

import sqlite3
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path


@dataclass(frozen=True)
class TelegramSourceConfig:
    source_key: str
    channel_id: int
    channel_title: str
    topic_id: int | None
    enabled: bool
    updated_at: str


class TelegramSourceConfigService:
    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self._initialize()

    def list_sources(self) -> list[TelegramSourceConfig]:
        with closing(self._connect()) as connection:
            rows = connection.execute(
                """
                SELECT source_key, channel_id, channel_title, topic_id, enabled, updated_at
                FROM telegram_sources
                ORDER BY channel_title COLLATE NOCASE ASC, topic_id ASC
                """
            ).fetchall()
        return [
            TelegramSourceConfig(
                source_key=str(row[0]),
                channel_id=int(row[1]),
                channel_title=str(row[2]),
                topic_id=int(row[3]) if row[3] is not None else None,
                enabled=bool(row[4]),
                updated_at=str(row[5]),
            )
            for row in rows
        ]

    def list_enabled_sources(self) -> list[TelegramSourceConfig]:
        with closing(self._connect()) as connection:
            rows = connection.execute(
                """
                SELECT source_key, channel_id, channel_title, topic_id, enabled, updated_at
                FROM telegram_sources
                WHERE enabled = 1
                ORDER BY channel_title COLLATE NOCASE ASC, topic_id ASC
                """
            ).fetchall()
        return [
            TelegramSourceConfig(
                source_key=str(row[0]),
                channel_id=int(row[1]),
                channel_title=str(row[2]),
                topic_id=int(row[3]) if row[3] is not None else None,
                enabled=bool(row[4]),
                updated_at=str(row[5]),
            )
            for row in rows
        ]

    def upsert_source(self, channel_id: int, channel_title: str, topic_id: int | None) -> TelegramSourceConfig:
        channel_title = channel_title.strip() or str(channel_id)
        normalized_topic = int(topic_id) if topic_id is not None else None
        source_key = self._source_key(channel_id, normalized_topic)
        updated_at = datetime.now().astimezone().isoformat(timespec="seconds")

        with closing(self._connect()) as connection:
            connection.execute(
                """
                INSERT INTO telegram_sources(source_key, channel_id, channel_title, topic_id, enabled, updated_at)
                VALUES(?, ?, ?, ?, 1, ?)
                ON CONFLICT(source_key)
                DO UPDATE SET
                    channel_title=excluded.channel_title,
                    topic_id=excluded.topic_id,
                    enabled=1,
                    updated_at=excluded.updated_at
                """,
                (source_key, int(channel_id), channel_title, normalized_topic, updated_at),
            )
            connection.commit()

        return TelegramSourceConfig(
            source_key=source_key,
            channel_id=int(channel_id),
            channel_title=channel_title,
            topic_id=normalized_topic,
            enabled=True,
            updated_at=updated_at,
        )

    def delete_source(self, source_key: str) -> None:
        with closing(self._connect()) as connection:
            connection.execute("DELETE FROM telegram_sources WHERE source_key = ?", (source_key,))
            connection.commit()

    def _initialize(self) -> None:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        with closing(self._connect()) as connection:
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS telegram_sources (
                    source_key TEXT PRIMARY KEY,
                    channel_id INTEGER NOT NULL,
                    channel_title TEXT NOT NULL,
                    topic_id INTEGER,
                    enabled INTEGER NOT NULL DEFAULT 1,
                    updated_at TEXT NOT NULL
                )
                """
            )
            connection.commit()

    def _connect(self) -> sqlite3.Connection:
        return sqlite3.connect(self.db_path)

    @staticmethod
    def _source_key(channel_id: int, topic_id: int | None) -> str:
        return f"{int(channel_id)}:{int(topic_id) if topic_id is not None else 0}"
