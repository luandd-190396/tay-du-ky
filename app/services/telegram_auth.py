from __future__ import annotations

import asyncio
import inspect
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from telethon import TelegramClient
from telethon.errors import (
    ApiIdInvalidError,
    FloodWaitError,
    PasswordHashInvalidError,
    PhoneCodeExpiredError,
    PhoneCodeInvalidError,
    PhoneNumberInvalidError,
    SessionPasswordNeededError,
)
from telethon.tl.types import User

from app.i18n import tr


class TelegramAuthError(Exception):
    """Raised when Telegram authentication fails."""


@dataclass(frozen=True)
class AuthenticatedUser:
    account_id: int
    phone: str
    username: str
    first_name: str
    last_name: str


@dataclass(frozen=True)
class AuthResult:
    status: str
    message: str
    user: Optional[AuthenticatedUser] = None


class TelegramAuthService:
    CONNECT_TIMEOUT_SECONDS = 20
    REQUEST_TIMEOUT_SECONDS = 30

    def __init__(self, sessions_dir: Path, api_id: str, api_hash: str) -> None:
        self.sessions_dir = sessions_dir
        self.api_id = api_id.strip()
        self.api_hash = api_hash.strip()
        self._client: Optional[TelegramClient] = None
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._loop_thread_id: Optional[int] = None
        self._phone = ""

    def start_login(self, phone: str) -> AuthResult:
        phone = phone.strip()

        if not self.api_id or not self.api_hash:
            raise TelegramAuthError(tr("service.missing_api"))
        if not phone:
            raise TelegramAuthError(tr("service.phone_required"))

        try:
            normalized_api_id = int(self.api_id)
        except ValueError as exc:
            raise TelegramAuthError(tr("service.api_id_integer")) from exc

        self.close()
        self._phone = phone
        session_path = self._build_session_path(phone)
        loop = self._ensure_event_loop()

        try:
            self._client = TelegramClient(str(session_path), normalized_api_id, self.api_hash, loop=loop)
            self._run(self._client.connect(), timeout=self.CONNECT_TIMEOUT_SECONDS)

            if self._run(self._client.is_user_authorized(), timeout=self.REQUEST_TIMEOUT_SECONDS):
                me = self._run(self._client.get_me(), timeout=self.REQUEST_TIMEOUT_SECONDS)
                return AuthResult(
                    status="authenticated",
                    message=tr("service.local_session_used"),
                    user=self._map_user(me),
                )

            self._run(self._client.send_code_request(phone), timeout=self.REQUEST_TIMEOUT_SECONDS)
            return AuthResult(status="code_sent", message=tr("service.otp_sent"))
        except ApiIdInvalidError as exc:
            self.close()
            raise TelegramAuthError(tr("service.api_invalid")) from exc
        except PhoneNumberInvalidError as exc:
            self.close()
            raise TelegramAuthError(tr("service.phone_invalid")) from exc
        except FloodWaitError as exc:
            self.close()
            raise TelegramAuthError(tr("service.telegram_wait", seconds=exc.seconds)) from exc
        except asyncio.TimeoutError as exc:
            self.close()
            raise TelegramAuthError(tr("service.connect_timeout")) from exc
        except Exception as exc:
            self.close()
            raise TelegramAuthError(tr("service.start_login_failed", error=exc)) from exc

    def restore_session(self, phone: str) -> AuthResult:
        phone = phone.strip()

        if not self.api_id or not self.api_hash:
            raise TelegramAuthError(tr("service.missing_api"))
        if not phone:
            raise TelegramAuthError(tr("service.no_saved_phone"))

        try:
            normalized_api_id = int(self.api_id)
        except ValueError as exc:
            raise TelegramAuthError(tr("service.api_id_integer")) from exc

        self.close()
        self._phone = phone
        session_path = self._build_session_path(phone)
        loop = self._ensure_event_loop()

        try:
            self._client = TelegramClient(str(session_path), normalized_api_id, self.api_hash, loop=loop)
            self._run(self._client.connect(), timeout=self.CONNECT_TIMEOUT_SECONDS)

            if self._run(self._client.is_user_authorized(), timeout=self.REQUEST_TIMEOUT_SECONDS):
                me = self._run(self._client.get_me(), timeout=self.REQUEST_TIMEOUT_SECONDS)
                return AuthResult(
                    status="restored",
                    message=tr("service.session_restored"),
                    user=self._map_user(me),
                )

            self.close()
            return AuthResult(
                status="session_missing",
                message=tr("service.session_missing"),
            )
        except ApiIdInvalidError as exc:
            self.close()
            raise TelegramAuthError(tr("service.api_invalid")) from exc
        except FloodWaitError as exc:
            self.close()
            raise TelegramAuthError(tr("service.telegram_wait", seconds=exc.seconds)) from exc
        except asyncio.TimeoutError as exc:
            self.close()
            raise TelegramAuthError(tr("service.restore_timeout")) from exc
        except Exception as exc:
            self.close()
            raise TelegramAuthError(tr("service.restore_failed", error=exc)) from exc

    def verify_code(self, code: str) -> AuthResult:
        client = self._require_client()
        code = code.strip()

        if not code:
            raise TelegramAuthError(tr("service.otp_required"))

        try:
            result = self._run(client.sign_in(phone=self._phone, code=code), timeout=self.REQUEST_TIMEOUT_SECONDS)
            user = self._map_user(result if isinstance(result, User) else self._run(client.get_me(), timeout=self.REQUEST_TIMEOUT_SECONDS))
            return AuthResult(status="authenticated", message=tr("service.login_success"), user=user)
        except SessionPasswordNeededError:
            return AuthResult(
                status="password_required",
                message=tr("service.password_required"),
            )
        except PhoneCodeInvalidError as exc:
            raise TelegramAuthError(tr("service.otp_invalid")) from exc
        except PhoneCodeExpiredError as exc:
            raise TelegramAuthError(tr("service.otp_expired")) from exc
        except asyncio.TimeoutError as exc:
            raise TelegramAuthError(tr("service.otp_timeout")) from exc
        except Exception as exc:
            raise TelegramAuthError(tr("service.otp_verify_failed", error=exc)) from exc

    def verify_password(self, password: str) -> AuthResult:
        client = self._require_client()
        password = password.strip()

        if not password:
            raise TelegramAuthError(tr("service.password_required_input"))

        try:
            result = self._run(client.sign_in(password=password), timeout=self.REQUEST_TIMEOUT_SECONDS)
            user = self._map_user(result if isinstance(result, User) else self._run(client.get_me(), timeout=self.REQUEST_TIMEOUT_SECONDS))
            return AuthResult(status="authenticated", message=tr("service.login_success"), user=user)
        except PasswordHashInvalidError as exc:
            raise TelegramAuthError(tr("service.password_invalid")) from exc
        except asyncio.TimeoutError as exc:
            raise TelegramAuthError(tr("service.password_timeout")) from exc
        except Exception as exc:
            raise TelegramAuthError(tr("service.password_verify_failed", error=exc)) from exc

    def close(self) -> None:
        if self._client is not None:
            try:
                self._run(self._client.disconnect(), timeout=10)
            finally:
                self._client = None

    def shutdown(self) -> None:
        try:
            self.close()
        finally:
            self._shutdown_event_loop()

    @staticmethod
    def delete_local_session(sessions_dir: Path, phone: str) -> int:
        """Delete the local Telethon session files for one phone number."""
        if not str(phone or "").strip():
            raise TelegramAuthError(tr("service.no_saved_phone"))
        safe_phones = TelegramAuthService._safe_phone_variants(phone)
        candidates: set[Path] = set()
        for safe_phone in safe_phones:
            base_session_path = sessions_dir / safe_phone
            candidates.update(
                Path(f"{base_session_path}{suffix}")
                for suffix in (".session", ".session-wal", ".session-shm", ".session-journal")
            )

        runtime_dir = sessions_dir / "runtime"
        if runtime_dir.exists():
            for safe_phone in safe_phones:
                candidates.update(runtime_dir.glob(f"{safe_phone}_runtime_*.session*"))
                candidates.update(runtime_dir.glob(f"{safe_phone}_dialogs_*.session*"))

        deleted = 0
        errors: list[str] = []
        for candidate in candidates:
            if not candidate.is_file():
                continue
            try:
                candidate.unlink()
                deleted += 1
            except OSError as exc:
                errors.append(f"{candidate.name}: {exc}")

        if errors:
            raise TelegramAuthError(tr("service.logout_delete_failed", error="; ".join(errors)))
        return deleted

    def _ensure_event_loop(self) -> asyncio.AbstractEventLoop:
        current_thread_id = threading.get_ident()
        if (
            self._loop is not None
            and not self._loop.is_closed()
            and self._loop_thread_id == current_thread_id
        ):
            asyncio.set_event_loop(self._loop)
            return self._loop

        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        self._loop = loop
        self._loop_thread_id = current_thread_id
        return loop

    def _shutdown_event_loop(self) -> None:
        if self._loop is None or self._loop.is_closed():
            self._loop = None
            self._loop_thread_id = None
            return

        asyncio.set_event_loop(self._loop)
        pending_tasks = [task for task in asyncio.all_tasks(self._loop) if not task.done()]
        for task in pending_tasks:
            task.cancel()

        if pending_tasks:
            self._loop.run_until_complete(asyncio.gather(*pending_tasks, return_exceptions=True))

        self._loop.run_until_complete(self._loop.shutdown_asyncgens())
        self._loop.close()
        self._loop = None
        self._loop_thread_id = None

    def _run(self, awaitable_or_result, timeout: int):
        if not inspect.isawaitable(awaitable_or_result):
            return awaitable_or_result

        loop = self._ensure_event_loop()
        return loop.run_until_complete(asyncio.wait_for(awaitable_or_result, timeout=timeout))

    def _require_client(self) -> TelegramClient:
        if self._client is None:
            raise TelegramAuthError(tr("service.session_expired"))
        return self._client

    def _build_session_path(self, phone: str) -> Path:
        return self.sessions_dir / self._safe_phone(phone)

    @staticmethod
    def _safe_phone(phone: str) -> str:
        safe_phone = "".join(char for char in phone if char.isdigit())
        return safe_phone or "telegram_session"

    @staticmethod
    def _safe_phone_variants(phone: str) -> set[str]:
        digits = TelegramAuthService._safe_phone(phone)
        legacy = "".join(char for char in phone if char.isdigit() or char == "+").replace("+", "plus_")
        return {digits, legacy or "telegram_session", f"plus_{digits}"}

    @staticmethod
    def _map_user(user: User) -> AuthenticatedUser:
        return AuthenticatedUser(
            account_id=user.id,
            phone=user.phone or "",
            username=user.username or "",
            first_name=user.first_name or "",
            last_name=user.last_name or "",
        )
