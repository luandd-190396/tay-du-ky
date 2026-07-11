from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime

import gspread
from google.oauth2.service_account import Credentials
from gspread.exceptions import WorksheetNotFound

from app.i18n import tr
from app.config.settings import AppSettings
from app.i18n import tr
from app.services.telegram_auth import AuthenticatedUser


class GoogleSheetsError(Exception):
    """Raised when writing to Google Sheets fails."""


@dataclass(frozen=True)
class LicenseInfo:
    telegram_id: str
    phone: str
    expires_at: str
    status: str
    role: str
    note: str
    is_valid: bool
    message: str
    days_remaining: int | None = None


class GoogleSheetsService:
    SCOPES = [
        "https://www.googleapis.com/auth/spreadsheets",
        "https://www.googleapis.com/auth/drive",
    ]
    HEADER = ["telegram_id", "phone", "expires_at", "status", "balance", "role", "note"]
    LEGACY_HEADER = ["timestamp", "account_id", "phone", "username", "first_name", "last_name"]

    def __init__(self, settings: AppSettings) -> None:
        self.settings = settings
        self._worksheet = None

    def append_account(self, user: AuthenticatedUser) -> None:
        worksheet = self._get_worksheet()
        existing_header = self._ensure_header(worksheet)
        existing_row = self._find_account_row(worksheet, str(user.account_id), existing_header)
        row_values = self._build_row_values(user, self._get_existing_row_values(worksheet, existing_row, existing_header))

        if existing_row is None:
            worksheet.append_row(row_values, value_input_option="USER_ENTERED")
            return

        worksheet.update(
            f"A{existing_row}:G{existing_row}",
            [row_values],
            value_input_option="USER_ENTERED",
        )

    def get_license_info(self, telegram_id: str) -> LicenseInfo:
        telegram_id = str(telegram_id).strip()
        if not telegram_id:
            raise GoogleSheetsError(tr("sheets.no_telegram_id"))

        worksheet = self._get_worksheet()
        existing_header = self._ensure_header(worksheet)
        row_index = self._find_account_row(worksheet, telegram_id, existing_header)
        if row_index is None:
            return LicenseInfo(
                telegram_id=telegram_id,
                phone="",
                expires_at="",
                status="missing",
                role="user",
                note="",
                is_valid=False,
                message=tr("sheets.license_missing"),
            )

        row_values = worksheet.row_values(row_index)
        row_map = self._row_to_map(row_values, existing_header)
        telegram_id_value = row_map.get("telegram_id", telegram_id).strip() or telegram_id
        phone = row_map.get("phone", "").strip()
        expires_at = row_map.get("expires_at", "").strip()
        status = row_map.get("status", "").strip()
        role = row_map.get("role", "").strip() or "user"
        note = row_map.get("note", "").strip()
        if not note:
            balance_like = row_map.get("balance", "").strip()
            if balance_like and not self._looks_like_number(balance_like):
                note = balance_like
        return self._evaluate_license(telegram_id_value, phone, expires_at, status, role, note)

    def describe_license(
        self,
        telegram_id: str,
        phone: str,
        expires_at: str,
        status: str,
        role: str,
        note: str,
    ) -> LicenseInfo:
        return self._evaluate_license(telegram_id, phone, expires_at, status, role, note)

    def update_balance_column_e(self, telegram_id: str, balance: float) -> None:
        telegram_id = str(telegram_id).strip()
        if not telegram_id:
            raise GoogleSheetsError(tr("sheets.balance_sync_missing_telegram_id"))

        worksheet = self._get_worksheet()
        existing_header = self._ensure_header(worksheet)
        row_index = self._find_account_row(worksheet, telegram_id, existing_header)
        if row_index is None:
            raise GoogleSheetsError(tr("sheets.balance_sync_account_not_found", telegram_id=telegram_id))

        balance_column = self._column_letter(existing_header.index("balance") + 1) if "balance" in existing_header else "E"
        worksheet.update(
            f"{balance_column}{row_index}",
            [[f"{float(balance):.2f}"]],
            value_input_option="USER_ENTERED",
        )

    def _get_worksheet(self):
        if self._worksheet is not None:
            return self._worksheet

        if not self.settings.google_sheet_id:
            raise GoogleSheetsError(tr("sheets.no_sheet_id"))

        try:
            if self.settings.google_service_account_info:
                credentials = Credentials.from_service_account_info(
                    self.settings.google_service_account_info,
                    scopes=self.SCOPES,
                )
            else:
                credentials_path = self.settings.resolved_google_service_account_path
                if credentials_path is None:
                    raise GoogleSheetsError(tr("sheets.no_service_account_env"))
                if not credentials_path.exists():
                    raise GoogleSheetsError(tr("sheets.no_service_account_file", path=credentials_path))
                credentials = Credentials.from_service_account_file(str(credentials_path), scopes=self.SCOPES)
            client = gspread.authorize(credentials)
            spreadsheet = client.open_by_key(self.settings.google_sheet_id)
            try:
                self._worksheet = spreadsheet.worksheet(self.settings.google_worksheet_name)
            except WorksheetNotFound:
                self._worksheet = spreadsheet.add_worksheet(
                    title=self.settings.google_worksheet_name,
                    rows=1000,
                    cols=len(self.HEADER),
                )
            return self._worksheet
        except GoogleSheetsError:
            raise
        except Exception as exc:
            raise GoogleSheetsError(tr("sheets.connect_failed", error=exc)) from exc

    def _ensure_header(self, worksheet) -> list[str]:
        existing_header = worksheet.row_values(1)
        normalized_header = [value.strip() for value in existing_header]
        if not normalized_header:
            worksheet.update("A1:G1", [self.HEADER], value_input_option="USER_ENTERED")
            return list(self.HEADER)

        if normalized_header[: len(self.LEGACY_HEADER)] == self.LEGACY_HEADER:
            worksheet.update("A1:G1", [self.HEADER], value_input_option="USER_ENTERED")
            return list(self.HEADER)

        merged_header = list(normalized_header)
        changed = False
        for index, column_name in enumerate(self.HEADER):
            if index < len(merged_header):
                if merged_header[index] != column_name and column_name not in merged_header:
                    merged_header[index] = column_name
                    changed = True
            else:
                merged_header.append(column_name)
                changed = True

        for column_name in self.HEADER:
            if column_name not in merged_header:
                merged_header.append(column_name)
                changed = True

        final_header = merged_header[: len(self.HEADER)]
        if final_header != normalized_header[: len(final_header)] or changed:
            worksheet.update("A1:G1", [final_header], value_input_option="USER_ENTERED")
        return final_header

    def _build_row_values(self, user: AuthenticatedUser, existing_values: dict[str, str]) -> list[str]:
        return [
            str(user.account_id),
            user.phone or "",
            existing_values.get("expires_at", ""),
            existing_values.get("status", "pending") or "pending",
            existing_values.get("balance", ""),
            existing_values.get("role", "user") or "user",
            existing_values.get("note", ""),
        ]

    def _find_account_row(self, worksheet, account_id: str, existing_header: list[str]) -> int | None:
        account_ids = worksheet.col_values(1)
        for row_index, value in enumerate(account_ids[1:], start=2):
            if value.strip() == account_id:
                return row_index

        legacy_account_ids = worksheet.col_values(2)
        for row_index, value in enumerate(legacy_account_ids[1:], start=2):
            if value.strip() == account_id:
                return row_index

        return None

    def _get_existing_row_values(self, worksheet, row_index: int | None, existing_header: list[str]) -> dict[str, str]:
        if row_index is None:
            return {
                "expires_at": "",
                "status": "pending",
                "balance": "",
                "role": "user",
                "note": "",
            }

        row_values = worksheet.row_values(row_index)
        is_legacy_row = (
            existing_header[: len(self.LEGACY_HEADER)] == self.LEGACY_HEADER
            or (len(row_values) >= len(self.LEGACY_HEADER) and not row_values[0].strip().isdigit())
        )
        if is_legacy_row:
            return {
                "expires_at": "",
                "status": "pending",
                "balance": "",
                "role": "user",
                "note": "",
            }

        row_map = self._row_to_map(row_values, existing_header)
        balance_value = row_map.get("balance", "").strip()
        note_value = row_map.get("note", "").strip()
        if not note_value and balance_value and not self._looks_like_number(balance_value):
            note_value = balance_value
            balance_value = ""
        return {
            "expires_at": row_map.get("expires_at", "").strip(),
            "status": row_map.get("status", "").strip() or "pending",
            "balance": balance_value,
            "role": row_map.get("role", "").strip() or "user",
            "note": note_value,
        }

    def _evaluate_license(
        self,
        telegram_id: str,
        phone: str,
        expires_at: str,
        status: str,
        role: str,
        note: str,
    ) -> LicenseInfo:
        normalized_status = (status or "").strip().lower()
        normalized_role = (role or "").strip().lower() or "user"
        if not normalized_status:
            normalized_status = "pending"

        if normalized_status != "active":
            return LicenseInfo(
                telegram_id=telegram_id,
                phone=phone,
                expires_at=expires_at,
                status=normalized_status,
                role=normalized_role,
                note=note,
                is_valid=False,
                message=self._status_message(normalized_status, expires_at),
            )

        expires_on = self.parse_expiry_date(expires_at)
        if expires_on is None:
            return LicenseInfo(
                telegram_id=telegram_id,
                phone=phone,
                expires_at=expires_at,
                status=normalized_status,
                role=normalized_role,
                note=note,
                is_valid=False,
                message=tr("sheets.invalid_expiry"),
            )

        days_remaining = (expires_on - date.today()).days
        if days_remaining < 0:
            return LicenseInfo(
                telegram_id=telegram_id,
                phone=phone,
                expires_at=expires_at,
                status=normalized_status,
                role=normalized_role,
                note=note,
                is_valid=False,
                message=tr("sheets.expired_on", date=expires_at),
                days_remaining=days_remaining,
            )

        if days_remaining == 0:
            message = tr("sheets.valid_until_today", date=expires_at)
        else:
            message = tr("sheets.valid_until_days", date=expires_at, days=days_remaining)

        return LicenseInfo(
            telegram_id=telegram_id,
            phone=phone,
            expires_at=expires_at,
            status=normalized_status,
            role=normalized_role,
            note=note,
            is_valid=True,
            message=message,
            days_remaining=days_remaining,
        )

    @staticmethod
    def _column_letter(index: int) -> str:
        result = ""
        while index > 0:
            index, remainder = divmod(index - 1, 26)
            result = chr(65 + remainder) + result
        return result

    @staticmethod
    def _looks_like_number(value: str) -> bool:
        try:
            float(value.replace(",", ""))
            return True
        except ValueError:
            return False

    @staticmethod
    def _row_to_map(row_values: list[str], header: list[str]) -> dict[str, str]:
        return {
            str(column_name).strip(): row_values[index].strip() if index < len(row_values) else ""
            for index, column_name in enumerate(header)
            if str(column_name).strip()
        }

    @staticmethod
    def parse_expiry_date(expires_at: str) -> date | None:
        value = expires_at.strip()
        if not value:
            return None

        for fmt in ("%Y-%m-%d", "%Y/%m/%d", "%Y-%m-%d %H:%M:%S", "%Y/%m/%d %H:%M:%S"):
            try:
                return datetime.strptime(value, fmt).date()
            except ValueError:
                continue
        return None

    @staticmethod
    def _status_message(status: str, expires_at: str) -> str:
        if status == "blocked":
            return tr("sheets.blocked")
        if status == "expired":
            if expires_at:
                return tr("sheets.expired_on", date=expires_at)
            return tr("sheets.expired")
        if status == "pending":
            return tr("sheets.pending")
        return tr("sheets.invalid_status", status=status)
