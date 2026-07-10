from __future__ import annotations

import asyncio
import os
import shutil
import threading
from datetime import datetime
from pathlib import Path
from queue import Empty, Queue
from typing import Optional
from uuid import uuid4

from telethon import TelegramClient, events

from app.config.settings import AppSettings
from app.i18n import tr
from app.services.telegram_source_config_service import TelegramSourceConfig, TelegramSourceConfigService
from app.services.signal_models import ListenerStateEvent, RuntimeEvent, RuntimeLogEvent, RuntimeSignalEvent
from app.services.signal_parser import SignalParseError, SignalParser


class TelegramSignalListenerService:
    def __init__(self, settings: AppSettings, phone: str) -> None:
        self.settings = settings
        self.phone = phone.strip()
        self._events: Queue[RuntimeEvent] = Queue()
        self._thread: Optional[threading.Thread] = None
        self._stop_event = threading.Event()
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._disconnect_event: Optional[asyncio.Event] = None
        self._client: Optional[TelegramClient] = None
        self._runtime_session_path: Optional[Path] = None
        self.source_config_service = TelegramSourceConfigService(settings.telegram_source_db_path)

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._run_thread, name="telegram-signal-listener", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        if self._loop is not None and not self._loop.is_closed():
            if self._disconnect_event is not None:
                self._loop.call_soon_threadsafe(self._disconnect_event.set)
        if self._thread is not None:
            self._thread.join(timeout=10)
        self._thread = None

    def drain_events(self) -> list[RuntimeEvent]:
        drained: list[RuntimeEvent] = []
        while True:
            try:
                drained.append(self._events.get_nowait())
            except Empty:
                break
        return drained

    def _run_thread(self) -> None:
        loop = asyncio.new_event_loop()
        self._loop = loop
        asyncio.set_event_loop(loop)
        try:
            loop.run_until_complete(self._listen())
        finally:
            pending = [task for task in asyncio.all_tasks(loop) if not task.done()]
            for task in pending:
                task.cancel()
            if pending:
                loop.run_until_complete(asyncio.gather(*pending, return_exceptions=True))
            loop.run_until_complete(loop.shutdown_asyncgens())
            loop.close()
            self._loop = None
            self._disconnect_event = None
            self._client = None
            self._cleanup_runtime_session()

    async def _listen(self) -> None:
        source_configs = self._load_source_configs()
        if not source_configs:
            self._push_log("warning", tr("signal.config_missing_channel"))
            self._push_state(False, tr("signal.config_missing_channel"))
            return
        if not self.phone:
            self._push_log("warning", tr("signal.session_phone_missing"))
            self._push_state(False, tr("signal.session_phone_missing"))
            return
        if not self.settings.telegram_api_id or not self.settings.telegram_api_hash:
            self._push_log("error", tr("service.missing_api"))
            self._push_state(False, tr("service.missing_api"))
            return

        session_path = self._prepare_runtime_session_path(self.phone)
        self._disconnect_event = asyncio.Event()

        try:
            client = TelegramClient(str(session_path), int(self.settings.telegram_api_id), self.settings.telegram_api_hash)
            self._client = client
            await client.connect()
            if not await client.is_user_authorized():
                self._push_log("error", tr("signal.session_unauthorized"))
                self._push_state(False, tr("signal.session_unauthorized"))
                return

            self._push_log(
                "success",
                tr(
                    "signal.listener_started",
                    channel_id=source_configs[0].channel_id,
                    topic_id=source_configs[0].topic_id or "-",
                ),
            )
            self._push_log("info", tr("signal.listener_new_only"))
            self._push_state(True, tr("signal.listener_connected"))

            @client.on(events.NewMessage())
            async def handle_message(event) -> None:
                matched_config = self._find_matching_source(source_configs, event)
                if matched_config is None:
                    return
                message = event.message
                message_text = message.message or ""
                try:
                    signal = SignalParser.parse(
                        source=matched_config.channel_title or getattr(event.chat, "title", None) or str(matched_config.channel_id),
                        message_id=message.id,
                        received_at=message.date.astimezone() if message.date else datetime.now().astimezone(),
                        text=message_text,
                    )
                except SignalParseError as exc:
                    self._push_log("warning", tr("signal.parse_failed", error=exc))
                    return

                self._events.put(RuntimeEvent(kind="signal", payload=RuntimeSignalEvent(signal=signal)))
                self._push_log(
                    "info",
                    tr("signal.received", symbol=signal.symbol, signal_type=signal.action.upper(), comment=signal.comment),
                )

            await self._disconnect_event.wait()
        except Exception as exc:
            self._push_log("error", tr("signal.listener_failed", error=exc))
            self._push_state(False, tr("signal.listener_failed", error=exc))
        finally:
            if self._client is not None:
                try:
                    await self._client.disconnect()
                except Exception:
                    pass
            self._client = None
            self._push_log("info", tr("signal.listener_stopped"))
            self._push_state(False, tr("signal.listener_stopped"))

    def _load_source_configs(self) -> list[TelegramSourceConfig]:
        sources = self.source_config_service.list_enabled_sources()
        if sources:
            return sources

        if self.settings.telegram_channel_id:
            return [
                TelegramSourceConfig(
                    source_key=f"env:{self.settings.telegram_channel_id}:{self.settings.telegram_topic_id or 0}",
                    channel_id=int(self.settings.telegram_channel_id),
                    channel_title=str(self.settings.telegram_channel_id),
                    topic_id=self.settings.telegram_topic_id,
                    enabled=True,
                    updated_at="",
                )
            ]
        return []

    def _find_matching_source(self, source_configs: list[TelegramSourceConfig], event) -> TelegramSourceConfig | None:
        message = event.message
        for config in source_configs:
            if not self._matches_chat(event, config.channel_id):
                continue
            if not self._matches_topic(message, config.topic_id):
                continue
            return config
        return None

    @staticmethod
    def _matches_chat(event, channel_id: int | None) -> bool:
        if not channel_id:
            return True

        peer = getattr(event.message, "peer_id", None)
        candidate_ids = {
            getattr(event, "chat_id", None),
            getattr(peer, "channel_id", None),
            getattr(peer, "chat_id", None),
            getattr(peer, "user_id", None),
        }
        normalized_candidates: set[int] = set()
        for candidate in candidate_ids:
            normalized_candidates.update(TelegramSignalListenerService._channel_id_variants(candidate))

        configured_ids = TelegramSignalListenerService._channel_id_variants(channel_id)
        return not configured_ids.isdisjoint(normalized_candidates)

    @staticmethod
    def _channel_id_variants(value: int | None) -> set[int]:
        if value is None:
            return set()

        absolute = abs(int(value))
        variants = {int(value), absolute, -absolute}
        channel_mark = 1_000_000_000_000
        if absolute >= channel_mark:
            raw_channel_id = absolute - channel_mark
            variants.update({raw_channel_id, -raw_channel_id})
        else:
            marked_channel_id = channel_mark + absolute
            variants.update({marked_channel_id, -marked_channel_id})
        return variants

    @staticmethod
    def _matches_topic(message, topic_id: int | None) -> bool:
        if not topic_id:
            return True

        candidates = TelegramSignalListenerService._extract_topic_candidates(message)
        return topic_id in candidates

    @staticmethod
    def _extract_topic_candidates(message) -> set[int]:
        reply_to = getattr(message, "reply_to", None)
        candidates = {
            getattr(message, "id", None),
            getattr(message, "reply_to_top_id", None),
            getattr(message, "reply_to_msg_id", None),
            getattr(reply_to, "reply_to_top_id", None),
            getattr(reply_to, "reply_to_msg_id", None),
            getattr(message, "top_msg_id", None),
            getattr(message, "thread_id", None),
        }
        return {int(candidate) for candidate in candidates if candidate is not None}

    @staticmethod
    def _format_topic_candidates(message) -> str:
        candidates = sorted(TelegramSignalListenerService._extract_topic_candidates(message))
        if not candidates:
            return "-"
        return ", ".join(str(candidate) for candidate in candidates)

    @staticmethod
    def _looks_like_signal(text: str) -> bool:
        normalized = (text or "").strip().lower()
        if not normalized:
            return False
        required_markers = ("symbol:", "type:", "comment:")
        return all(marker in normalized for marker in required_markers)

    def _push_log(self, level: str, message: str) -> None:
        self._events.put(
            RuntimeEvent(
                kind="log",
                payload=RuntimeLogEvent(
                    timestamp=datetime.now().astimezone(),
                    level=level,
                    message=message,
                ),
            )
        )

    def _push_state(self, connected: bool, message: str) -> None:
        self._events.put(
            RuntimeEvent(
                kind="state",
                payload=ListenerStateEvent(
                    connected=connected,
                    message=message,
                ),
            )
        )

    def _build_session_path(self, phone: str) -> Path:
        safe_phone = "".join(char for char in phone if char.isdigit() or char == "+").replace("+", "plus_")
        safe_phone = safe_phone or "telegram_session"
        return self.settings.sessions_dir / safe_phone

    def _prepare_runtime_session_path(self, phone: str) -> Path:
        base_session_path = self._build_session_path(phone)
        runtime_dir = self.settings.sessions_dir / "runtime"
        runtime_dir.mkdir(parents=True, exist_ok=True)

        runtime_name = f"{base_session_path.name}_runtime_{os.getpid()}_{uuid4().hex[:8]}"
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

        # Fallback: if no source session is available yet, use the standard path.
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
