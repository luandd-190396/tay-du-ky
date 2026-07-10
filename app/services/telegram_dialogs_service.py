from __future__ import annotations

import asyncio
import os
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Optional
from uuid import uuid4

from telethon import TelegramClient

from app.config.settings import AppSettings


@dataclass(frozen=True)
class TelegramDialogItem:
    channel_id: int
    title: str
    username: str
    kind: str


class TelegramDialogsService:
    def __init__(self, settings: AppSettings) -> None:
        self.settings = settings
        self._runtime_session_path: Optional[Path] = None

    def list_channels_and_groups(self, phone: str) -> list[TelegramDialogItem]:
        phone = (phone or "").strip()
        if not phone:
            return []
        if not self.settings.telegram_api_id or not self.settings.telegram_api_hash:
            return []

        session_path = self._prepare_runtime_session_path(phone)
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        try:
            return loop.run_until_complete(self._list_dialogs(session_path))
        finally:
            pending = [task for task in asyncio.all_tasks(loop) if not task.done()]
            for task in pending:
                task.cancel()
            if pending:
                loop.run_until_complete(asyncio.gather(*pending, return_exceptions=True))
            loop.run_until_complete(loop.shutdown_asyncgens())
            loop.close()
            self._cleanup_runtime_session()

    async def _list_dialogs(self, session_path: Path) -> list[TelegramDialogItem]:
        client = TelegramClient(str(session_path), int(self.settings.telegram_api_id), self.settings.telegram_api_hash)
        dialogs: list[TelegramDialogItem] = []
        try:
            await client.connect()
            if not await client.is_user_authorized():
                return []

            async for dialog in client.iter_dialogs(limit=500):
                entity = dialog.entity
                if not (getattr(entity, "megagroup", False) or getattr(entity, "broadcast", False)):
                    continue
                title = (dialog.name or "").strip()
                if not title:
                    continue
                username = (getattr(entity, "username", None) or "").strip()
                dialogs.append(
                    TelegramDialogItem(
                        channel_id=int(dialog.id),
                        title=title,
                        username=username,
                        kind="group" if getattr(entity, "megagroup", False) else "channel",
                    )
                )
        finally:
            try:
                await client.disconnect()
            except Exception:
                pass

        dialogs.sort(key=lambda item: item.title.lower())
        return dialogs

    def _build_session_path(self, phone: str) -> Path:
        safe_phone = "".join(char for char in phone if char.isdigit() or char == "+").replace("+", "plus_")
        safe_phone = safe_phone or "telegram_session"
        return self.settings.sessions_dir / safe_phone

    def _prepare_runtime_session_path(self, phone: str) -> Path:
        base_session_path = self._build_session_path(phone)
        runtime_dir = self.settings.sessions_dir / "runtime"
        runtime_dir.mkdir(parents=True, exist_ok=True)

        runtime_name = f"{base_session_path.name}_dialogs_{os.getpid()}_{uuid4().hex[:8]}"
        runtime_session_path = runtime_dir / runtime_name

        copied = False
        for suffix in (".session", ".session-wal", ".session-shm", ".session-journal"):
            source = Path(f"{base_session_path}{suffix}")
            if not source.exists() or not source.is_file():
                continue
            target = Path(f"{runtime_session_path}{suffix}")
            shutil.copy2(source, target)
            copied = True

        if copied:
            self._runtime_session_path = runtime_session_path
            return runtime_session_path

        self._runtime_session_path = None
        return base_session_path

    def _cleanup_runtime_session(self) -> None:
        if self._runtime_session_path is None:
            return

        try:
            for suffix in (".session", ".session-wal", ".session-shm", ".session-journal"):
                candidate = Path(f"{self._runtime_session_path}{suffix}")
                if candidate.exists() and candidate.is_file():
                    candidate.unlink()
        except OSError:
            pass
        finally:
            self._runtime_session_path = None
