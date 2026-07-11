from __future__ import annotations

import calendar
import sys
import re
from concurrent.futures import Future, ProcessPoolExecutor, ThreadPoolExecutor
from datetime import date, datetime, timedelta
from pathlib import Path
from queue import Empty, Queue

from PySide6.QtCore import QSize, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QIcon, QPixmap
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QComboBox,
    QDialog,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHeaderView,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)
from shiboken6 import isValid

from app.config.settings import AppSettings
from app.i18n import localize_text, normalize_language, set_language, tr
from app.services.app_state import AppState, AppStateService
from app.services.google_sheets import GoogleSheetsService, LicenseInfo
from app.services.mt5_account_service import MT5AccountConfig, MT5AccountService
from app.services.mt5_launcher import MT5LauncherError, MT5LauncherService
from app.services.mt5_multi_trade_service import process_account_signal
from app.services.mt5_trade_service import MT5TradeService, MT5TradeServiceError
from app.services.runtime_log_file_service import RuntimeLogFileService
from app.services.signal_models import AccountSnapshot, DailyProfitSnapshot, ListenerStateEvent, ParsedSignal, PositionSnapshot, RuntimeEvent, RuntimeLogEvent, RuntimeSignalEvent, TradeExecutionResult
from app.services.symbol_mapping_service import SymbolMapping, SymbolMappingService
from app.services.system_metrics_service import SystemMetricsService, SystemMetricsSnapshot
from app.services.telegram_dialogs_service import TelegramDialogItem, TelegramDialogsService
from app.services.telegram_auth import TelegramAuthError, TelegramAuthService
from app.services.telegram_source_config_service import TelegramSourceConfig, TelegramSourceConfigService
from app.services.telegram_signal_listener import TelegramSignalListenerService
from app.ui.fluent_icons import fluent_icon, fluent_pixmap


class DashboardWindow(QMainWindow):
    def __init__(self, settings: AppSettings, context: dict[str, str]) -> None:
        super().__init__()
        self.settings = settings
        self.context = context
        self.app_state_service = AppStateService(settings.app_state_path)
        self.app_state = self.app_state_service.load()
        self.current_language = normalize_language(self.context.get("language") or self.app_state.language)
        set_language(self.current_language)
        self.sheets_service = GoogleSheetsService(settings)
        self.mt5_account_service = MT5AccountService(settings.mt5_accounts_db_path)
        self.mt5_launcher = MT5LauncherService()
        self.license_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="license-watch")
        self.runtime_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="signal-runtime")
        self.mt5_trade_executor = ProcessPoolExecutor(
            max_workers=max(1, int(getattr(settings, "mt5_multi_trade_max_workers", 4) or 4)),
        )
        self.mt5_service = MT5TradeService(settings)
        self.symbol_mapping_service = SymbolMappingService(settings.symbol_mapping_db_path)
        self.telegram_source_config_service = TelegramSourceConfigService(settings.telegram_source_db_path)
        self.telegram_dialogs_service = TelegramDialogsService(settings)
        self.log_file_service = RuntimeLogFileService(settings.logs_dir)
        self.metrics_service = SystemMetricsService(base_dir=settings.base_dir, logs_dir=settings.logs_dir, data_dir=settings.data_dir)
        self.signal_listener: TelegramSignalListenerService | None = None
        self.runtime_result_queue: Queue[tuple[str, object, Future]] = Queue()
        self.license_result_queue: Queue[Future] = Queue()
        self.current_view = "dashboard"
        self.sidebar_visible = True
        self.license_poll_in_progress = False
        self.mt5_refresh_in_progress = False
        self.license_locked = False
        self.logout_requested = False
        self.current_license = self._build_license_from_context()
        self.user_mt5_terminal_path = self.app_state.mt5_terminal_path.strip()
        self.user_mt5_default_lot = self.app_state.mt5_default_lot if self.app_state.mt5_default_lot > 0 else self.settings.mt5_default_lot
        self.mt5_accounts: list[MT5AccountConfig] = []
        self.selected_mt5_account_key = ""
        self.signal_entries: list[dict[str, object]] = []
        self.system_logs: list[RuntimeLogEvent] = []
        self.current_positions: list[PositionSnapshot] = []
        self.account_snapshot: AccountSnapshot | None = None
        self.mt5_ping_ms: int | None = None
        self.last_balance_sync_date: date | None = None
        self.last_balance_sync_attempt_date: date | None = None
        self.balance_sync_in_progress = False
        self.system_metrics: SystemMetricsSnapshot | None = None
        self.system_metrics_labels: dict[str, QLabel] = {}
        self.footer_metrics_labels: dict[str, QLabel] = {}
        self.auto_trading_enabled = True
        self.auto_trading_before_license_lock = True
        self.auto_trading_chip: QPushButton | None = None
        self.auto_trading_card_status_label: QLabel | None = None
        self.auto_trading_card_detail_label: QLabel | None = None
        self.daily_pl_year = date.today().year
        self.daily_pl_month = date.today().month
        self.daily_pl_currency = "USD"
        self.daily_pl_refresh_in_progress = False
        self.daily_pl_summary_labels: dict[str, dict[str, QLabel]] = {}
        self.daily_pl_month_label: QLabel | None = None
        self.daily_pl_calendar_layout: QGridLayout | None = None
        self.daily_pl_calendar_cells: list[QFrame] = []
        self.daily_pl_data: dict[date, DailyProfitSnapshot] = {}
        self.log_files_table: QTableWidget | None = None
        self.log_file_body_layout: QVBoxLayout | None = None
        self.log_file_selected_label: QLabel | None = None
        self.log_file_paths: list[Path] = []
        self.selected_log_file_path: Path | None = None
        self.dashboard_shell: QWidget | None = None
        self.signals_table: QTableWidget | None = None
        self.positions_table: QTableWidget | None = None
        self.total_profit_label: QLabel | None = None
        self.logs_body_layout: QVBoxLayout | None = None
        self.metric_value_labels: dict[str, QLabel] = {}
        self.footer_time_label: QLabel | None = None
        self.mapping_signal_input: QLineEdit | None = None
        self.mapping_broker_input: QLineEdit | None = None
        self.mapping_status_label: QLabel | None = None
        self.mapping_table: QTableWidget | None = None
        self.mapping_context_label: QLabel | None = None
        self.mapping_account_selector: QComboBox | None = None
        self.telegram_channel_combo: QComboBox | None = None
        self.telegram_topic_input: QLineEdit | None = None
        self.telegram_config_status_label: QLabel | None = None
        self.telegram_config_table: QTableWidget | None = None
        self.telegram_dialog_options: list[TelegramDialogItem] = []
        self.mt5_account_selector: QComboBox | None = None
        self.mt5_accounts_name_input: QLineEdit | None = None
        self.mt5_accounts_path_input: QLineEdit | None = None
        self.mt5_accounts_lot_input: QLineEdit | None = None
        self.mt5_accounts_status_label: QLabel | None = None
        self.mt5_accounts_table: QTableWidget | None = None
        self.user_mt5_path_input: QLineEdit | None = None
        self.user_mt5_lot_input: QLineEdit | None = None
        self.user_mt5_status_label: QLabel | None = None
        self.account_context_label: QLabel | None = None
        self.mt5_card_detail_label: QLabel | None = None
        self.mt5_card_status_label: QLabel | None = None
        self.license_card: QFrame | None = None
        self.license_icon_box: QLabel | None = None
        self.license_badge_label: QLabel | None = None
        self.license_primary_label: QLabel | None = None
        self.license_status_label: QLabel | None = None
        self.license_detail_label: QLabel | None = None
        self.license_note_label: QLabel | None = None
        self.lock_title_label: QLabel | None = None
        self.lock_message_label: QLabel | None = None
        self.lock_expiry_label: QLabel | None = None
        self.lock_note_label: QLabel | None = None
        self._bootstrap_mt5_accounts()

        self.setWindowTitle(tr("app.title_dashboard"))
        self._apply_window_icon()
        self.resize(1540, 980)
        self.setMinimumSize(1360, 860)
        self.setStyleSheet(
            """
            QMainWindow { background: #08111d; }
            QWidget { background: transparent; color: #eaf1ff; }
            QFrame#Sidebar { background: #081423; border-right: 1px solid rgba(255,255,255,0.08); }
            QFrame#Surface, QFrame#Panel {
                background: qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 #111d2d, stop:1 #0b1422);
                border: 1px solid rgba(255,255,255,0.08);
                border-radius: 18px;
            }
            QFrame#Card {
                background: qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 #111c2b, stop:1 #0d1522);
                border: 1px solid rgba(255,255,255,0.07);
                border-radius: 16px;
            }
            QFrame#Footer {
                background: #081423;
                border-top: 1px solid rgba(255,255,255,0.08);
            }
            QLabel#Headline { font-size: 18px; font-weight: 700; color: #f7fbff; }
            QLabel#Caption { font-size: 11px; color: #8ea0bb; }
            QLabel#NavText { font-size: 13px; color: #d9e4f7; }
            QLabel#Value { font-size: 16px; font-weight: 700; color: #f7fbff; }
            QLabel#MetricValue { font-size: 18px; font-weight: 700; color: #f7fbff; }
            QLabel#MetricSub { font-size: 11px; color: #8ea0bb; }
            QLabel#Green { color: #49df68; font-weight: 700; }
            QLabel#Blue { color: #4da7ff; font-weight: 700; }
            QLabel#Orange { color: #ffbe55; font-weight: 700; }
            QLabel#LogTime { color: #9db0ca; font-size: 11px; }
            QLabel#LogText { color: #e6eefb; font-size: 12px; }
            QPushButton#NavButton {
                background: transparent;
                border: none;
                border-radius: 14px;
                text-align: left;
                padding: 14px 16px;
                color: #d9e4f7;
                font-size: 13px;
                font-weight: 600;
            }
            QPushButton#NavButton:hover { background: rgba(46,114,255,0.10); }
            QPushButton#NavButton[active="true"] {
                background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #183d96, stop:1 #1b56d8);
                border: 1px solid rgba(93,144,255,0.45);
            }
            QPushButton#TopButton {
                background: rgba(255,255,255,0.04);
                border: 1px solid rgba(255,255,255,0.08);
                border-radius: 12px;
                padding: 10px 14px;
                color: #f3f7ff;
                font-size: 12px;
                font-weight: 600;
            }
            QPushButton#WindowButton {
                background: transparent;
                border: none;
                color: #d7e2f7;
                padding: 6px 8px;
                font-size: 14px;
            }
            QPushButton#LogoutButton {
                background: rgba(255, 92, 92, 0.08);
                border: 1px solid rgba(255, 112, 112, 0.22);
                border-radius: 10px;
                padding: 8px 10px;
                color: #ff9d9d;
                font-size: 11px;
                font-weight: 700;
            }
            QPushButton#LogoutButton:hover {
                background: rgba(255, 92, 92, 0.16);
                border-color: rgba(255, 130, 130, 0.42);
            }
            QTableWidget {
                background: transparent;
                border: none;
                gridline-color: rgba(255,255,255,0.07);
                color: #e9f1ff;
                font-size: 12px;
            }
            QHeaderView::section {
                background: transparent;
                border: none;
                border-bottom: 1px solid rgba(255,255,255,0.08);
                color: #b4c3d9;
                padding: 10px 8px;
                font-size: 12px;
                font-weight: 600;
            }
            QTableCornerButton::section {
                background: transparent;
                border: none;
            }
            QScrollArea { border: none; background: transparent; }
            QScrollBar:vertical {
                background: transparent;
                width: 10px;
                margin: 6px 2px 6px 0;
            }
            QScrollBar::handle:vertical {
                background: rgba(120, 149, 196, 0.55);
                min-height: 36px;
                border-radius: 5px;
            }
            QScrollBar::handle:vertical:hover {
                background: rgba(147, 180, 233, 0.78);
            }
            QScrollBar::add-line:vertical,
            QScrollBar::sub-line:vertical,
            QScrollBar::add-page:vertical,
            QScrollBar::sub-page:vertical {
                background: transparent;
                height: 0;
            }
            QScrollBar:horizontal {
                background: transparent;
                height: 10px;
                margin: 0 6px 2px 6px;
            }
            QScrollBar::handle:horizontal {
                background: rgba(120, 149, 196, 0.55);
                min-width: 36px;
                border-radius: 5px;
            }
            QScrollBar::handle:horizontal:hover {
                background: rgba(147, 180, 233, 0.78);
            }
            QScrollBar::add-line:horizontal,
            QScrollBar::sub-line:horizontal,
            QScrollBar::add-page:horizontal,
            QScrollBar::sub-page:horizontal {
                background: transparent;
                width: 0;
            }
            """
        )

        self.dashboard_shell = self._build_dashboard_shell()
        self.setCentralWidget(self.dashboard_shell)
        self._start_license_watchers()
        self._start_signal_runtime()

    def _t(self, key: str, **kwargs) -> str:
        return tr(key, **kwargs)

    def _lt(self, text: str) -> str:
        return localize_text(text)

    def _widget_ref(self, attr_name: str):
        widget = getattr(self, attr_name)
        if widget is None:
            return None
        if not isValid(widget):
            setattr(self, attr_name, None)
            return None
        return widget

    def _reset_dashboard_widget_refs(self) -> None:
        self.dashboard_shell = None
        self.signals_table = None
        self.positions_table = None
        self.total_profit_label = None
        self.logs_body_layout = None
        self.metric_value_labels = {}
        self.system_metrics_labels = {}
        self.footer_metrics_labels = {}
        self.auto_trading_chip = None
        self.daily_pl_summary_labels = {}
        self.daily_pl_month_label = None
        self.daily_pl_calendar_layout = None
        self.daily_pl_calendar_cells = []
        self.log_files_table = None
        self.log_file_body_layout = None
        self.log_file_selected_label = None
        self.log_file_paths = []
        self.selected_log_file_path = None
        self.footer_time_label = None
        self.auto_trading_card_status_label = None
        self.auto_trading_card_detail_label = None
        self.mapping_signal_input = None
        self.mapping_broker_input = None
        self.mapping_status_label = None
        self.mapping_table = None
        self.mapping_context_label = None
        self.mapping_account_selector = None
        self.telegram_channel_combo = None
        self.telegram_topic_input = None
        self.telegram_config_status_label = None
        self.telegram_config_table = None
        self.telegram_dialog_options = []
        self.mt5_account_selector = None
        self.mt5_accounts_name_input = None
        self.mt5_accounts_path_input = None
        self.mt5_accounts_lot_input = None
        self.mt5_accounts_status_label = None
        self.mt5_accounts_table = None
        self.user_mt5_path_input = None
        self.user_mt5_lot_input = None
        self.user_mt5_status_label = None
        self.account_context_label = None
        self.mt5_card_detail_label = None
        self.mt5_card_status_label = None
        self.license_card = None
        self.license_icon_box = None
        self.license_badge_label = None
        self.license_primary_label = None
        self.license_status_label = None
        self.license_detail_label = None
        self.license_note_label = None

    def _reset_lock_widget_refs(self) -> None:
        self.lock_title_label = None
        self.lock_message_label = None
        self.lock_expiry_label = None
        self.lock_note_label = None

    def _save_app_state(
        self,
        *,
        telegram_phone: str | None = None,
        mt5_terminal_path: str | None = None,
        mt5_default_lot: float | None = None,
        selected_mt5_account_key: str | None = None,
        language: str | None = None,
    ) -> None:
        self.app_state = AppState(
            telegram_phone=self.app_state.telegram_phone if telegram_phone is None else telegram_phone,
            mt5_terminal_path=self.app_state.mt5_terminal_path if mt5_terminal_path is None else mt5_terminal_path,
            mt5_default_lot=self.app_state.mt5_default_lot if mt5_default_lot is None else mt5_default_lot,
            selected_mt5_account_key=(
                self.app_state.selected_mt5_account_key
                if selected_mt5_account_key is None
                else selected_mt5_account_key
            ),
            language=self.app_state.language if language is None else language,
        )
        self.app_state_service.save(self.app_state)

    def _parse_lot_input(self, raw_value: str) -> float:
        try:
            value = float(str(raw_value or "").strip())
        except ValueError as exc:
            raise ValueError(self._t("settings.lot_invalid")) from exc
        if value <= 0:
            raise ValueError(self._t("settings.lot_invalid"))
        return value

    def _save_language(self) -> None:
        self._save_app_state(language=self.current_language)

    def _toggle_language(self) -> None:
        self.current_language = "en" if self.current_language == "vi" else "vi"
        set_language(self.current_language)
        self.context["language"] = self.current_language
        self._save_language()
        self.current_license = self.sheets_service.describe_license(
            telegram_id=self.current_license.telegram_id,
            phone=self.current_license.phone,
            expires_at=self.current_license.expires_at,
            status=self.current_license.status,
            role=self.current_license.role,
            note=self.current_license.note,
        )
        if self.license_locked:
            self._reset_dashboard_widget_refs()
            self._reset_lock_widget_refs()
            self.setWindowTitle(self._t("app.title_license"))
            self.setCentralWidget(self._build_license_lock_screen(self.current_license.message))
            return

        self._reset_dashboard_widget_refs()
        self._reset_lock_widget_refs()
        self.setWindowTitle(self._t("app.title_dashboard"))
        self.dashboard_shell = self._build_dashboard_shell()
        self.setCentralWidget(self.dashboard_shell)

    def _switch_view(self, view_name: str) -> None:
        if view_name not in {"dashboard", "settings", "logs", "daily_pl", "mt5_accounts"}:
            view_name = "dashboard"
        if self.current_view == view_name:
            return
        self.current_view = view_name
        if not self.license_locked:
            self._reset_dashboard_widget_refs()
            self._reset_lock_widget_refs()
            self.dashboard_shell = self._build_dashboard_shell()
            self.setCentralWidget(self.dashboard_shell)

    def _build_dashboard_shell(self) -> QWidget:
        central = QWidget()
        root_layout = QVBoxLayout(central)
        root_layout.setContentsMargins(0, 0, 0, 0)
        root_layout.setSpacing(0)

        body = QHBoxLayout()
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(0)
        body.addWidget(self._build_sidebar())
        body.addWidget(self._build_content(), 1)

        root_layout.addLayout(body, 1)
        root_layout.addWidget(self._build_footer())
        return central

    def _build_license_from_context(self) -> LicenseInfo:
        days_remaining_raw = (self.context.get("license_days_remaining") or "").strip()
        try:
            days_remaining = int(days_remaining_raw)
        except ValueError:
            days_remaining = None

        return LicenseInfo(
            telegram_id=(self.context.get("telegram_id") or "").strip(),
            phone=(self.context.get("telegram_phone") or "").strip(),
            expires_at=(self.context.get("license_expires_at") or "").strip(),
            status=(self.context.get("license_status") or "").strip(),
            role=(self.context.get("license_role") or "user").strip() or "user",
            note=(self.context.get("license_note") or "").strip(),
            is_valid=((self.context.get("license_status") or "").strip().lower() == "active"),
            message=(self.context.get("license_message") or "").strip(),
            days_remaining=days_remaining,
        )

    def _build_sidebar(self) -> QWidget:
        sidebar = QFrame()
        sidebar.setObjectName("Sidebar")
        sidebar.setFixedWidth(240)
        sidebar.setVisible(self.sidebar_visible)
        self.sidebar_widget = sidebar

        layout = QVBoxLayout(sidebar)
        layout.setContentsMargins(12, 20, 12, 20)
        layout.setSpacing(14)

        logo = QLabel()
        logo.setAlignment(Qt.AlignCenter)
        pix = QPixmap(str(self.settings.logo_image_path))
        if not pix.isNull():
            logo.setPixmap(pix.scaled(180, 180, Qt.KeepAspectRatio, Qt.SmoothTransformation))
        layout.addWidget(logo)

        version = QLabel(self.settings.app_version)
        version.setAlignment(Qt.AlignCenter)
        version.setObjectName("Caption")
        layout.addWidget(version)

        nav_items = [
            (self._t("dashboard.nav_dashboard"), "dashboard", self.current_view == "dashboard", "dashboard"),
            (self._t("dashboard.nav_mt5_accounts"), "wallet", self.current_view == "mt5_accounts", "mt5_accounts"),
            (self._t("dashboard.nav_daily_pl"), "chart", self.current_view == "daily_pl", "daily_pl"),
            (self._t("dashboard.nav_settings"), "settings", self.current_view == "settings", "settings"),
            (self._t("dashboard.nav_logs"), "document", self.current_view == "logs", "logs"),
        ]
        for text, icon_name, active, target_view in nav_items:
            if target_view == "mt5_accounts" and not self._is_admin():
                continue
            button = QPushButton(text)
            button.setObjectName("NavButton")
            button.setProperty("active", active)
            button.setIcon(fluent_icon(icon_name, color="#ffffff" if active else "#d9e4f7"))
            button.setIconSize(QSize(20, 20))
            button.setCursor(Qt.PointingHandCursor)
            button.clicked.connect(lambda _checked=False, view_name=target_view: self._switch_view(view_name))
            layout.addWidget(button)

        layout.addStretch(1)
        layout.addWidget(self._build_profile_card())
        return sidebar

    def _build_profile_card(self) -> QWidget:
        card = QFrame()
        card.setObjectName("Card")
        card_layout = QVBoxLayout(card)
        card_layout.setContentsMargins(14, 14, 14, 14)
        card_layout.setSpacing(10)

        row = QHBoxLayout()
        row.setSpacing(12)

        avatar = QLabel()
        avatar.setFixedSize(56, 56)
        pix = QPixmap(str(self.settings.logo_image_path))
        if not pix.isNull():
            avatar.setPixmap(pix.scaled(56, 56, Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation))
        row.addWidget(avatar)

        info = QVBoxLayout()
        name = QLabel(self.context.get("telegram_name") or "Ton Ngo Khong")
        name.setObjectName("Headline")
        username = QLabel(f"@{self.context.get('telegram_username') or 'tayduky_trading'}")
        username.setObjectName("Caption")
        account_id = QLabel(f"{self._t('common.label_id')}: {self.context.get('telegram_id') or '123456789'}")
        account_id.setObjectName("Caption")
        info.addWidget(name)
        info.addWidget(username)
        info.addWidget(account_id)
        row.addLayout(info, 1)
        card_layout.addLayout(row)

        logout_button = QPushButton(self._t("dashboard.logout"))
        logout_button.setObjectName("LogoutButton")
        logout_button.setIcon(fluent_icon("logout", color="#ff9d9d"))
        logout_button.setIconSize(QSize(17, 17))
        logout_button.setCursor(Qt.PointingHandCursor)
        logout_button.clicked.connect(self._logout_telegram)
        card_layout.addWidget(logout_button)
        return card

    def _logout_telegram(self) -> None:
        answer = QMessageBox.question(
            self,
            self._t("dashboard.logout_confirm_title"),
            self._t("dashboard.logout_confirm_message"),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return

        if self.signal_listener is not None:
            self.signal_listener.stop()
            self.signal_listener = None

        phone = (self.context.get("telegram_phone") or self.app_state.telegram_phone).strip()
        try:
            TelegramAuthService.delete_local_session(self.settings.sessions_dir, phone)
        except TelegramAuthError as exc:
            QMessageBox.critical(self, self._t("dashboard.logout_error_title"), str(exc))
            return

        self._save_app_state(telegram_phone="")
        self.context["telegram_phone"] = ""
        self.logout_requested = True
        self.close()

    def _is_admin(self) -> bool:
        return (self.current_license.role or "").strip().lower() == "admin"

    def _apply_window_icon(self) -> None:
        icon_path = self.settings.app_icon_path
        if icon_path is not None and icon_path.exists():
            self.setWindowIcon(QIcon(str(icon_path)))

    def _is_user(self) -> bool:
        return (self.current_license.role or "").strip().lower() == "user"

    def _bootstrap_mt5_accounts(self) -> None:
        if not self._is_admin():
            self.selected_mt5_account_key = ""
            self.context["selected_mt5_account_key"] = ""
            self.context["mt5_terminal_path"] = self.user_mt5_terminal_path
            self.mt5_accounts = []
            return

        legacy_path = (self.context.get("mt5_terminal_path") or self.user_mt5_terminal_path or "").strip()
        if legacy_path:
            preferred_name = Path(legacy_path).parent.name or Path(legacy_path).stem or "MT5"
            self.mt5_account_service.ensure_legacy_account(
                legacy_path,
                preferred_name=preferred_name,
                default_lot=self.user_mt5_default_lot,
                set_active=not self.app_state.selected_mt5_account_key.strip(),
            )

        self.mt5_accounts = self.mt5_account_service.list_accounts()
        selected_key = (self.context.get("selected_mt5_account_key") or self.app_state.selected_mt5_account_key or "").strip()
        selected = self.mt5_account_service.get_account(selected_key) if selected_key else None
        if selected is None:
            selected = self.mt5_account_service.get_active_account()
        if selected is None and self.mt5_accounts:
            selected = self.mt5_account_service.set_active(self.mt5_accounts[0].account_key) or self.mt5_accounts[0]
        if selected is not None:
            self._apply_selected_mt5_account(selected, persist=True, refresh_runtime=False)
        else:
            self.context["mt5_terminal_path"] = legacy_path

    def _reload_mt5_accounts(self) -> None:
        self.mt5_accounts = self.mt5_account_service.list_accounts()

    def _selected_mt5_account(self) -> MT5AccountConfig | None:
        if not self._is_admin():
            return None
        selected_key = str(self.selected_mt5_account_key or "").strip()
        if selected_key:
            selected = self.mt5_account_service.get_account(selected_key)
            if selected is not None:
                return selected
        selected = self.mt5_account_service.get_active_account()
        if selected is not None:
            self.selected_mt5_account_key = selected.account_key
        return selected

    def _selected_mt5_terminal_path(self) -> str:
        if not self._is_admin():
            return self.user_mt5_terminal_path
        selected = self._selected_mt5_account()
        if selected is not None:
            return selected.terminal_path
        return (self.context.get("mt5_terminal_path") or "").strip()

    def _apply_selected_mt5_account(
        self,
        account: MT5AccountConfig,
        *,
        persist: bool,
        refresh_runtime: bool,
    ) -> None:
        if not self._is_admin():
            return
        self.selected_mt5_account_key = account.account_key
        self.context["selected_mt5_account_key"] = account.account_key
        self.context["mt5_terminal_path"] = account.terminal_path
        if persist:
            self._save_app_state(
                selected_mt5_account_key=account.account_key,
            )
        if refresh_runtime:
            self.account_snapshot = None
            self.current_positions = []
            self.mt5_ping_ms = None
            self.last_balance_sync_date = None
            self.last_balance_sync_attempt_date = None
            self._refresh_metrics_panel()
            self._refresh_positions_table()
            self._load_daily_pl_history()
            self._refresh_mt5_state()

    def _start_signal_runtime(self) -> None:
        self.signal_listener = TelegramSignalListenerService(
            self.settings,
            self.context.get("telegram_phone", ""),
        )
        if self.auto_trading_enabled:
            self.signal_listener.start()

        self.signal_event_timer = QTimer(self)
        self.signal_event_timer.setInterval(800)
        self.signal_event_timer.timeout.connect(self._poll_runtime_events)
        self.signal_event_timer.start()

        self.mt5_refresh_timer = QTimer(self)
        self.mt5_refresh_timer.setInterval(1_000)
        self.mt5_refresh_timer.timeout.connect(self._refresh_mt5_state)
        self.mt5_refresh_timer.start()

        self.footer_clock_timer = QTimer(self)
        self.footer_clock_timer.setInterval(1_000)
        self.footer_clock_timer.timeout.connect(self._refresh_footer_clock)
        self.footer_clock_timer.start()

        self.metrics_timer = QTimer(self)
        self.metrics_timer.setInterval(2_000)
        self.metrics_timer.timeout.connect(self._refresh_system_metrics)
        self.metrics_timer.start()

        QTimer.singleShot(0, self._poll_runtime_events)
        QTimer.singleShot(0, self._refresh_mt5_state)
        QTimer.singleShot(0, self._refresh_footer_clock)
        QTimer.singleShot(0, self._refresh_system_metrics)

    def _poll_runtime_events(self) -> None:
        if self.signal_listener is None:
            self._poll_async_results()
            return

        for event in self.signal_listener.drain_events():
            if event.kind == "signal":
                self._handle_runtime_signal(event.payload)
            elif event.kind == "log":
                self._append_log(event.payload)
            elif event.kind == "state":
                self._handle_listener_state(event.payload)
        self._poll_async_results()

    def _poll_async_results(self) -> None:
        while True:
            try:
                kind, payload, future = self.runtime_result_queue.get_nowait()
            except Empty:
                break

            if kind == "trade":
                self._after_trade_processed(int(payload), future)
            elif kind == "multi_trade":
                self._after_multi_trade_processed(int(payload), future)
            elif kind == "mt5_refresh":
                self._after_mt5_state_refreshed(str(payload or ""), future)
            elif kind == "balance_sync":
                self._after_balance_synced(payload, future)
            elif kind == "telegram_dialogs":
                self._after_telegram_dialogs_loaded(future)
            elif kind == "daily_pl":
                self._after_daily_pl_loaded(payload, future)

        while True:
            try:
                future = self.license_result_queue.get_nowait()
            except Empty:
                break
            self._after_license_polled(future)

    def _handle_runtime_signal(self, payload: RuntimeSignalEvent) -> None:
        signal = payload.signal
        self.signal_entries.insert(
            0,
            {
                "message_id": signal.message_id,
                "signal": signal,
                "status_code": "received",
            },
        )
        self._refresh_signals_table()

        if self._is_admin():
            targets = self.mt5_account_service.list_auto_trade_accounts()
            if not targets:
                self._update_signal_status(signal.message_id, "ignored")
                self._append_log(self._make_log("warning", self._t("signal.multi_no_enabled_accounts")))
                return
            future = self.runtime_executor.submit(self._process_signal_for_mt5_accounts, targets, signal)
            future.add_done_callback(
                lambda completed, message_id=signal.message_id: self.runtime_result_queue.put(
                    ("multi_trade", message_id, completed)
                )
            )
            return

        future = self.runtime_executor.submit(
            self.mt5_service.process_signal,
            self._selected_mt5_terminal_path(),
            signal,
            SymbolMappingService.USER_SCOPE,
            self.user_mt5_default_lot,
        )
        future.add_done_callback(
            lambda completed, message_id=signal.message_id: self.runtime_result_queue.put(
                ("trade", message_id, completed)
            )
        )

    def _process_signal_for_mt5_accounts(
        self,
        accounts: list[MT5AccountConfig],
        signal: ParsedSignal,
    ) -> list[tuple[MT5AccountConfig, TradeExecutionResult | None, str]]:
        futures = [
            self.mt5_trade_executor.submit(process_account_signal, self.settings, account, signal)
            for account in accounts
        ]
        return [future.result() for future in futures]

    def _after_multi_trade_processed(self, message_id: int, future: Future) -> None:
        try:
            executions = future.result()
        except Exception as exc:
            self._update_signal_status(message_id, "failed")
            self._append_log(self._make_log("error", self._t("signal.multi_unexpected_error", error=exc)))
            return

        success_count = 0
        ignored_count = 0
        failed_count = 0
        successful_status = ""
        for account, result, error in executions:
            account_label = account.display_name
            if result is not None and result.account is not None:
                account_label = f"{account.display_name} (#{result.account.login})"
            if result is None:
                failed_count += 1
                self._append_log(
                    self._make_log(
                        "error",
                        self._t(
                            "signal.multi_account_failed",
                            account=account_label,
                            error=self._lt(error),
                        ),
                    )
                )
                continue

            for log_event in result.logs:
                self._append_log(
                    RuntimeLogEvent(
                        timestamp=log_event.timestamp,
                        level=log_event.level,
                        message=f"[{account_label}] {log_event.message}",
                    )
                )

            if result.success:
                success_count += 1
                successful_status = successful_status or result.status_code
            elif result.status_code == "ignored":
                ignored_count += 1
            else:
                failed_count += 1

            if account.account_key == self.selected_mt5_account_key:
                self.current_positions = result.positions
                if result.account is not None:
                    self.account_snapshot = result.account

        if success_count:
            self._update_signal_status(message_id, successful_status or "opened")
        elif failed_count:
            self._update_signal_status(message_id, "failed")
        else:
            self._update_signal_status(message_id, "ignored")

        self._append_log(
            self._make_log(
                "success" if success_count and not failed_count else "warning",
                self._t(
                    "signal.multi_summary",
                    success=success_count,
                    ignored=ignored_count,
                    failed=failed_count,
                ),
            )
        )
        self._refresh_metrics_panel()
        self._refresh_positions_table()
        self._refresh_mt5_state()

    def _after_trade_processed(self, message_id: int, future: Future) -> None:
        signal_entry = next((entry for entry in self.signal_entries if entry["message_id"] == message_id), None)
        signal = signal_entry["signal"] if signal_entry is not None else None
        try:
            result = future.result()
        except MT5TradeServiceError as exc:
            self._update_signal_status(message_id, "failed")
            self._append_log(
                self._make_log(
                    "error",
                    self._t(
                        "signal.trade_failed",
                        symbol=signal.symbol if signal is not None else "UNKNOWN",
                        comment=signal.comment if signal is not None else "-",
                        error=exc,
                    ),
                )
            )
            return
        except Exception as exc:
            self._update_signal_status(message_id, "failed")
            self._append_log(
                self._make_log(
                    "error",
                    self._t(
                        "signal.trade_failed",
                        symbol=signal.symbol if signal is not None else "UNKNOWN",
                        comment=signal.comment if signal is not None else "-",
                        error=exc,
                    ),
                )
            )
            return

        self._update_signal_status(message_id, result.status_code if result.success or result.status_code == "ignored" else "failed")
        for log_event in result.logs:
            self._append_log(log_event)
        self.current_positions = result.positions
        self._refresh_positions_table()
        if result.account is not None:
            self.account_snapshot = result.account
            self._refresh_metrics_panel()

    def _handle_listener_state(self, payload: ListenerStateEvent) -> None:
        self.auto_trading_enabled = payload.connected
        self._update_auto_trading_chip()

    def _refresh_mt5_state(self) -> None:
        if self.mt5_refresh_in_progress or self.license_locked:
            return
        mt5_path = self._selected_mt5_terminal_path()
        if not mt5_path:
            return

        self.mt5_refresh_in_progress = True
        future = self.runtime_executor.submit(self.mt5_service.fetch_terminal_state, mt5_path)
        future.add_done_callback(
            lambda completed, requested_path=mt5_path: self.runtime_result_queue.put(
                ("mt5_refresh", requested_path, completed)
            )
        )

    def _after_mt5_state_refreshed(self, requested_path: str, future: Future) -> None:
        self.mt5_refresh_in_progress = False
        path_is_stale = self._normalize_path_text(requested_path) != self._normalize_path_text(
            self._selected_mt5_terminal_path()
        )
        try:
            account, positions, logs, ping_ms = future.result()
        except MT5TradeServiceError as exc:
            if path_is_stale:
                QTimer.singleShot(0, self._refresh_mt5_state)
                return
            self.mt5_ping_ms = None
            self._append_log(self._make_log("warning", str(exc)))
            return
        except Exception as exc:
            if path_is_stale:
                QTimer.singleShot(0, self._refresh_mt5_state)
                return
            self.mt5_ping_ms = None
            self._append_log(self._make_log("warning", str(exc)))
            return

        if path_is_stale:
            QTimer.singleShot(0, self._refresh_mt5_state)
            return

        self.mt5_ping_ms = ping_ms
        if account is not None:
            self.account_snapshot = account
            self._refresh_metrics_panel()
            self._trigger_daily_balance_sync()
        self.current_positions = positions
        self._refresh_positions_table()
        for log_event in logs:
            self._append_log(log_event)

    def _trigger_daily_balance_sync(self) -> None:
        if self.account_snapshot is None or self.balance_sync_in_progress:
            return

        if self._is_admin():
            return

        sync_date = date.today()
        if self.last_balance_sync_attempt_date == sync_date:
            return

        telegram_id = str(self.context.get("telegram_id") or "").strip()
        if not telegram_id:
            return

        self.balance_sync_in_progress = True
        balance_value = float(self.account_snapshot.balance)
        future = self.license_executor.submit(
            self.sheets_service.update_balance_column_e,
            telegram_id,
            balance_value,
        )
        future.add_done_callback(
            lambda completed, payload=(sync_date, balance_value): self.runtime_result_queue.put(("balance_sync", payload, completed))
        )

    def _after_balance_synced(self, payload: object, future: Future) -> None:
        self.balance_sync_in_progress = False
        sync_date, balance_value = payload
        self.last_balance_sync_attempt_date = sync_date

        try:
            future.result()
            self.last_balance_sync_date = sync_date
            self._append_log(
                self._make_log(
                    "info",
                    self._t("dashboard.balance_sync_success", balance=f"{balance_value:,.2f}"),
                )
            )
        except Exception as exc:
            self._append_log(
                self._make_log("warning", self._t("dashboard.balance_sync_failed", error=exc))
            )

    def _build_content(self) -> QWidget:
        if self.current_view == "settings":
            return self._build_settings_content()
        if self.current_view == "logs":
            return self._build_logs_content()
        if self.current_view == "daily_pl":
            return self._build_daily_pl_content()
        if self.current_view == "mt5_accounts":
            return self._build_mt5_accounts_content()

        content = QWidget()
        outer = QVBoxLayout(content)
        outer.setContentsMargins(16, 16, 16, 16)
        outer.setSpacing(16)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        viewport = QWidget()
        layout = QVBoxLayout(viewport)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(16)

        layout.addWidget(self._build_topbar())
        layout.addLayout(self._build_status_cards())
        layout.addWidget(self._build_metrics_panel())

        tables = QHBoxLayout()
        tables.setSpacing(16)
        tables.addWidget(self._build_signals_panel(), 1)
        tables.addWidget(self._build_positions_panel(), 1)
        layout.addLayout(tables)

        layout.addWidget(self._build_logs_panel())
        layout.addStretch(1)
        scroll.setWidget(viewport)
        outer.addWidget(scroll)
        return content

    def _build_settings_content(self) -> QWidget:
        content = QWidget()
        outer = QVBoxLayout(content)
        outer.setContentsMargins(16, 16, 16, 16)
        outer.setSpacing(16)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        viewport = QWidget()
        layout = QVBoxLayout(viewport)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(16)

        layout.addWidget(self._build_topbar())
        layout.addWidget(self._build_settings_panel())
        layout.addStretch(1)

        scroll.setWidget(viewport)
        outer.addWidget(scroll)
        return content

    def _build_logs_content(self) -> QWidget:
        content = QWidget()
        outer = QVBoxLayout(content)
        outer.setContentsMargins(16, 16, 16, 16)
        outer.setSpacing(16)

        outer.addWidget(self._build_topbar())

        body = QHBoxLayout()
        body.setSpacing(16)
        body.addWidget(self._build_log_files_panel(), 0)
        body.addWidget(self._build_log_entries_panel(), 1)
        outer.addLayout(body, 1)

        self._load_available_log_files()
        self._refresh_selected_log_file()
        return content

    def _build_daily_pl_content(self) -> QWidget:
        content = QWidget()
        outer = QVBoxLayout(content)
        outer.setContentsMargins(16, 16, 16, 16)
        outer.setSpacing(16)

        outer.addWidget(self._build_topbar())
        outer.addWidget(self._build_daily_pl_panel(), 1)
        QTimer.singleShot(0, self._load_daily_pl_history)
        return content

    def _build_daily_pl_panel(self) -> QWidget:
        panel = QFrame()
        panel.setObjectName("Panel")
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(18, 18, 18, 18)
        layout.setSpacing(16)

        header = QHBoxLayout()
        header.setSpacing(12)
        title_col = QVBoxLayout()
        title = QLabel(self._t("dashboard.daily_pl_title"))
        title.setStyleSheet("font-size: 20px; font-weight: 700; color: #f7fbff;")
        subtitle = QLabel(self._t("dashboard.daily_pl_subtitle"))
        subtitle.setObjectName("Caption")
        subtitle.setWordWrap(True)
        title_col.addWidget(title)
        title_col.addWidget(subtitle)
        header.addLayout(title_col)
        header.addStretch(1)

        currency_chip = QLabel(self.daily_pl_currency)
        currency_chip.setAlignment(Qt.AlignCenter)
        currency_chip.setStyleSheet(
            "padding: 10px 18px; border-radius: 12px; border: 1px solid rgba(93,161,255,0.35); "
            "background: rgba(77,167,255,0.12); color: #f3f7ff; font-size: 12px; font-weight: 700;"
        )
        header.addWidget(currency_chip)
        layout.addLayout(header)

        nav = QHBoxLayout()
        nav.setSpacing(12)
        nav.addStretch(1)

        prev_button = QPushButton("<")
        prev_button.setObjectName("TopButton")
        prev_button.clicked.connect(lambda _checked=False: self._shift_daily_pl_month(-1))
        nav.addWidget(prev_button)

        month_label = QLabel(self._daily_pl_month_text())
        month_label.setAlignment(Qt.AlignCenter)
        month_label.setStyleSheet("font-size: 18px; font-weight: 700; color: #f7fbff; min-width: 180px;")
        self.daily_pl_month_label = month_label
        nav.addWidget(month_label)

        next_button = QPushButton(">")
        next_button.setObjectName("TopButton")
        next_button.clicked.connect(lambda _checked=False: self._shift_daily_pl_month(1))
        nav.addWidget(next_button)

        nav.addStretch(1)
        layout.addLayout(nav)

        weekdays = QHBoxLayout()
        weekdays.setSpacing(0)
        weekday_labels = ["T2", "T3", "T4", "T5", "T6", "T7", "CN"]
        for weekday in weekday_labels:
            label = QLabel(weekday)
            label.setAlignment(Qt.AlignCenter)
            label.setStyleSheet("font-size: 12px; font-weight: 700; color: #d3ddec; min-width: 96px; padding: 8px 0;")
            weekdays.addWidget(label, 1)
        layout.addLayout(weekdays)

        calendar_panel = QFrame()
        calendar_panel.setObjectName("Card")
        calendar_layout = QGridLayout(calendar_panel)
        calendar_layout.setContentsMargins(0, 0, 0, 0)
        calendar_layout.setSpacing(0)
        self.daily_pl_calendar_layout = calendar_layout
        layout.addWidget(calendar_panel)

        stats_row = QHBoxLayout()
        stats_row.setSpacing(12)
        stats_row.addWidget(self._build_daily_pl_stat_card("total", "dashboard.daily_pl_total"))
        stats_row.addWidget(self._build_daily_pl_stat_card("best", "dashboard.daily_pl_best_day"))
        stats_row.addWidget(self._build_daily_pl_stat_card("worst", "dashboard.daily_pl_worst_day"))
        stats_row.addWidget(self._build_daily_pl_stat_card("win_rate", "dashboard.daily_pl_win_rate"))
        stats_row.addWidget(self._build_daily_pl_stat_card("trading_days", "dashboard.daily_pl_trading_days"))
        layout.addLayout(stats_row)

        self._render_daily_pl_placeholder()
        return panel

    def _build_daily_pl_stat_card(self, key: str, title_key: str) -> QWidget:
        card = QFrame()
        card.setObjectName("Card")
        card.setMinimumHeight(104)
        layout = QVBoxLayout(card)
        layout.setContentsMargins(16, 14, 16, 14)
        layout.setSpacing(4)

        title = QLabel(self._t(title_key))
        title.setObjectName("Caption")
        value = QLabel("--")
        value.setStyleSheet("font-size: 18px; font-weight: 700; color: #f7fbff;")
        subtitle = QLabel("--")
        subtitle.setObjectName("Caption")

        layout.addWidget(title)
        layout.addWidget(value)
        layout.addWidget(subtitle)
        self.daily_pl_summary_labels[key] = {"value": value, "subtitle": subtitle}
        return card

    def _daily_pl_month_text(self) -> str:
        return self._t(
            "dashboard.daily_pl_month_label",
            month=self.daily_pl_month,
            year=self.daily_pl_year,
        )

    def _shift_daily_pl_month(self, delta: int) -> None:
        month_index = self.daily_pl_year * 12 + (self.daily_pl_month - 1) + delta
        self.daily_pl_year = month_index // 12
        self.daily_pl_month = month_index % 12 + 1
        month_label = self._widget_ref("daily_pl_month_label")
        if month_label is not None:
            month_label.setText(self._daily_pl_month_text())
        self._load_daily_pl_history()

    def _load_daily_pl_history(self) -> None:
        if self.daily_pl_refresh_in_progress or self.license_locked:
            return

        mt5_path = self._selected_mt5_terminal_path()
        if not mt5_path:
            self.daily_pl_data = {}
            self._render_daily_pl_placeholder()
            return

        self.daily_pl_refresh_in_progress = True
        requested_month = (self.daily_pl_year, self.daily_pl_month)
        future = self.runtime_executor.submit(
            self.mt5_service.fetch_daily_profit_history,
            mt5_path,
            self.daily_pl_year,
            self.daily_pl_month,
        )
        future.add_done_callback(lambda completed, payload=requested_month: self.runtime_result_queue.put(("daily_pl", payload, completed)))

    def _after_daily_pl_loaded(self, payload: object, future: Future) -> None:
        self.daily_pl_refresh_in_progress = False
        requested_month = payload if isinstance(payload, tuple) and len(payload) == 2 else None
        try:
            snapshots = future.result()
        except Exception as exc:
            self.daily_pl_data = {}
            self._render_daily_pl_placeholder(message=str(exc))
            return

        if requested_month != (self.daily_pl_year, self.daily_pl_month):
            self._load_daily_pl_history()
            return

        self.daily_pl_data = {snapshot.day: snapshot for snapshot in snapshots}
        month_label = self._widget_ref("daily_pl_month_label")
        if month_label is not None:
            month_label.setText(self._daily_pl_month_text())
        self._render_daily_pl_view()

    def _render_daily_pl_placeholder(self, message: str | None = None) -> None:
        calendar_layout = self._widget_ref("daily_pl_calendar_layout")
        if calendar_layout is None:
            return
        self._clear_layout(calendar_layout)
        self._render_daily_pl_weekday_header(calendar_layout)
        weeks = calendar.Calendar(firstweekday=0).monthdatescalendar(self.daily_pl_year, self.daily_pl_month)
        for row_index, week in enumerate(weeks, start=1):
            for column_index, day in enumerate(week):
                calendar_layout.addWidget(self._build_daily_pl_day_cell(day), row_index, column_index)
        self._update_daily_pl_stats()

        if message:
            self._append_log(self._make_log("warning", message))

    def _render_daily_pl_view(self) -> None:
        calendar_layout = self._widget_ref("daily_pl_calendar_layout")
        if calendar_layout is None:
            return

        self._clear_layout(calendar_layout)
        self._render_daily_pl_weekday_header(calendar_layout)

        weeks = calendar.Calendar(firstweekday=0).monthdatescalendar(self.daily_pl_year, self.daily_pl_month)
        for row_index, week in enumerate(weeks, start=1):
            for column_index, day in enumerate(week):
                calendar_layout.addWidget(self._build_daily_pl_day_cell(day), row_index, column_index)

        self._update_daily_pl_stats()

    def _render_daily_pl_weekday_header(self, calendar_layout: QGridLayout) -> None:
        weekday_labels = ["T2", "T3", "T4", "T5", "T6", "T7", "CN"]
        for column_index, weekday in enumerate(weekday_labels):
            label = QLabel(weekday)
            label.setAlignment(Qt.AlignCenter)
            label.setStyleSheet("padding: 10px 0; color: #93a7c2; font-size: 11px; font-weight: 700;")
            calendar_layout.addWidget(label, 0, column_index)

    def _build_daily_pl_day_cell(self, day: date) -> QWidget:
        snapshot = self.daily_pl_data.get(day)
        profit = snapshot.profit if snapshot is not None else 0.0
        is_current_month = day.month == self.daily_pl_month and day.year == self.daily_pl_year
        is_today = day == date.today()
        is_positive = profit > 0
        is_negative = profit < 0

        cell = QFrame()
        cell.setMinimumSize(96, 94)
        cell.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        border_color = "rgba(74, 222, 128, 0.85)" if is_today else "rgba(40, 72, 112, 0.9)"
        fill_color = "rgba(15, 23, 38, 0.95)"
        if is_positive:
            accent = "rgba(73, 223, 104, 0.30)"
        elif is_negative:
            accent = "rgba(255, 93, 93, 0.28)"
        else:
            accent = "rgba(255, 255, 255, 0.04)"
        cell.setStyleSheet(
            "QFrame {"
            f"background: {fill_color};"
            f"border: 1px solid {border_color};"
            f"border-left: 1px solid {accent};"
            "}"
        )

        layout = QVBoxLayout(cell)
        layout.setContentsMargins(12, 10, 12, 10)
        layout.setSpacing(10)

        day_label = QLabel(str(day.day))
        day_label.setAlignment(Qt.AlignLeft | Qt.AlignTop)
        day_label.setStyleSheet(
            "background: transparent; border: none; font-size: 14px; font-weight: 700;"
            + (" color: #f7fbff;" if is_current_month else " color: #67758d;")
        )
        layout.addWidget(day_label)

        profit_label = QLabel(self._format_signed_number(profit))
        profit_label.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        if is_positive:
            profit_label.setStyleSheet("background: transparent; border: none; font-size: 15px; font-weight: 700; color: #49df68;")
        elif is_negative:
            profit_label.setStyleSheet("background: transparent; border: none; font-size: 15px; font-weight: 700; color: #ff5d5d;")
        else:
            profit_label.setStyleSheet("background: transparent; border: none; font-size: 15px; font-weight: 700; color: #7f91a9;")
        layout.addWidget(profit_label)
        layout.addStretch(1)
        return cell

    def _update_daily_pl_stats(self) -> None:
        stats = [snapshot for snapshot in self.daily_pl_data.values() if snapshot.day.month == self.daily_pl_month and snapshot.day.year == self.daily_pl_year]
        total_profit = sum(snapshot.profit for snapshot in stats)
        trade_days = len([snapshot for snapshot in stats if snapshot.deals_count > 0])
        win_days = len([snapshot for snapshot in stats if snapshot.profit > 0])
        loss_days = len([snapshot for snapshot in stats if snapshot.profit < 0])

        best_snapshot = max(stats, key=lambda snapshot: snapshot.profit, default=None)
        worst_snapshot = min(stats, key=lambda snapshot: snapshot.profit, default=None)
        win_rate = (win_days / trade_days * 100.0) if trade_days else None

        self._set_daily_pl_stat_value("total", self._format_signed_number(total_profit), self._t("dashboard.daily_pl_total_subtitle"))
        self._set_daily_pl_stat_value(
            "best",
            self._format_signed_number(best_snapshot.profit) if best_snapshot is not None else "--",
            best_snapshot.day.strftime("%d/%m/%Y") if best_snapshot is not None else self._t("common.no_data"),
        )
        self._set_daily_pl_stat_value(
            "worst",
            self._format_signed_number(worst_snapshot.profit) if worst_snapshot is not None else "--",
            worst_snapshot.day.strftime("%d/%m/%Y") if worst_snapshot is not None else self._t("common.no_data"),
        )
        self._set_daily_pl_stat_value(
            "win_rate",
            f"{win_rate:.2f}%" if win_rate is not None else "0.00%",
            self._t("dashboard.daily_pl_win_rate_subtitle", days=trade_days),
        )
        self._set_daily_pl_stat_value(
            "trading_days",
            str(trade_days),
            self._t("dashboard.daily_pl_days_subtitle", wins=win_days, losses=loss_days),
        )

    def _set_daily_pl_stat_value(self, key: str, value: str, subtitle: str) -> None:
        card = self.daily_pl_summary_labels.get(key)
        if not card:
            return
        value_label = card.get("value")
        subtitle_label = card.get("subtitle")
        if value_label is not None:
            value_label.setText(value)
        if subtitle_label is not None:
            subtitle_label.setText(subtitle)

    @staticmethod
    def _clear_layout(layout: QGridLayout) -> None:
        while layout.count():
            item = layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()

    def _render_daily_pl_placeholder_grid(self) -> None:
        calendar_layout = self._widget_ref("daily_pl_calendar_layout")
        if calendar_layout is None:
            return
        self._clear_layout(calendar_layout)
        self._render_daily_pl_weekday_header(calendar_layout)
        weeks = calendar.Calendar(firstweekday=0).monthdatescalendar(self.daily_pl_year, self.daily_pl_month)
        for row_index, week in enumerate(weeks, start=1):
            for column_index, day in enumerate(week):
                calendar_layout.addWidget(self._build_daily_pl_day_cell(day), row_index, column_index)


    def _build_log_files_panel(self) -> QWidget:
        panel = QFrame()
        panel.setObjectName("Panel")
        panel.setMinimumWidth(380)
        panel.setMaximumWidth(460)
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(self._panel_header(self._t("dashboard.log_files_title"), show_more=False))

        table = QTableWidget(0, 3)
        table.setHorizontalHeaderLabels([
            self._t("dashboard.log_file_col_name"),
            self._t("dashboard.log_file_col_size"),
            self._t("dashboard.log_file_col_updated"),
        ])
        table.horizontalHeader().setDefaultSectionSize(120)
        table.cellClicked.connect(self._on_log_file_selected)
        self.log_files_table = table
        self._fill_table(table, [], "log_files")
        layout.addWidget(table)
        return panel

    def _build_log_entries_panel(self) -> QWidget:
        panel = QFrame()
        panel.setObjectName("Panel")
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(self._panel_header(self._t("dashboard.logs_title"), show_more=False))

        info_bar = QWidget()
        info_row = QHBoxLayout(info_bar)
        info_row.setContentsMargins(16, 10, 16, 6)
        info_row.setSpacing(8)
        caption = QLabel(f"{self._t('dashboard.log_file_active')}: ")
        caption.setObjectName("Caption")
        selected = QLabel("--")
        selected.setStyleSheet("font-size: 12px; color: #dbe7fb; font-weight: 600;")
        self.log_file_selected_label = selected
        info_row.addWidget(caption)
        info_row.addWidget(selected, 1)
        layout.addWidget(info_bar)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)

        body = QVBoxLayout()
        body.setContentsMargins(16, 8, 16, 16)
        body.setSpacing(10)
        self.log_file_body_layout = body
        wrapper = QWidget()
        wrapper.setLayout(body)
        scroll.setWidget(wrapper)
        layout.addWidget(scroll, 1)
        return panel

    def _load_available_log_files(self) -> None:
        table = self._widget_ref("log_files_table")
        if table is None:
            return

        log_files = [path for path in self.settings.logs_dir.glob("*.log") if path.is_file()]
        log_files.sort(key=lambda path: path.stat().st_mtime, reverse=True)
        self.log_file_paths = log_files

        rows: list[tuple[str, ...]] = []
        for path in log_files:
            stat = path.stat()
            size_kb = stat.st_size / 1024
            rows.append(
                (
                    path.name,
                    f"{size_kb:.1f} KB",
                    datetime.fromtimestamp(stat.st_mtime).strftime("%d/%m %H:%M"),
                )
            )

        table.clearContents()
        table.setRowCount(len(rows))
        self._fill_table(table, rows, "log_files")

        if self.selected_log_file_path not in self.log_file_paths:
            self.selected_log_file_path = self.log_file_paths[0] if self.log_file_paths else None

        if self.selected_log_file_path is not None:
            selected_index = self.log_file_paths.index(self.selected_log_file_path)
            table.selectRow(selected_index)

    def _on_log_file_selected(self, row: int, _column: int) -> None:
        if row < 0 or row >= len(self.log_file_paths):
            return
        self.selected_log_file_path = self.log_file_paths[row]
        self._refresh_selected_log_file()

    def _refresh_selected_log_file(self) -> None:
        log_file_body_layout = self._widget_ref("log_file_body_layout")
        log_file_selected_label = self._widget_ref("log_file_selected_label")
        if log_file_body_layout is None:
            return

        while log_file_body_layout.count():
            item = log_file_body_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()
                continue

        if self.selected_log_file_path is None:
            if log_file_selected_label is not None:
                log_file_selected_label.setText("--")
            empty = QLabel(self._t("dashboard.logs_empty"))
            empty.setObjectName("Caption")
            log_file_body_layout.addWidget(empty)
            log_file_body_layout.addStretch(1)
            return

        if log_file_selected_label is not None:
            log_file_selected_label.setText(self.selected_log_file_path.name)

        events = self._parse_log_file(self.selected_log_file_path)
        if not events:
            empty = QLabel(self._t("dashboard.logs_file_empty"))
            empty.setObjectName("Caption")
            log_file_body_layout.addWidget(empty)
            log_file_body_layout.addStretch(1)
            return

        for log_event in events:
            log_file_body_layout.addWidget(self._build_log_row_widget(log_event))
        log_file_body_layout.addStretch(1)

    @staticmethod
    def _parse_log_file(file_path: Path, max_lines: int = 300) -> list[RuntimeLogEvent]:
        try:
            lines = file_path.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            return []

        pattern = re.compile(r"^\[(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})\] \[([^\]]+)\] (.*)$")
        events: list[RuntimeLogEvent] = []
        for raw_line in reversed(lines[-max_lines:]):
            line = raw_line.strip()
            if not line:
                continue
            match = pattern.match(line)
            if match is None:
                events.append(RuntimeLogEvent(timestamp=datetime.now().astimezone(), level="info", message=line))
                continue
            timestamp_str, level, message = match.groups()
            try:
                parsed_time = datetime.strptime(timestamp_str, "%Y-%m-%d %H:%M:%S").astimezone()
            except ValueError:
                parsed_time = datetime.now().astimezone()
            events.append(RuntimeLogEvent(timestamp=parsed_time, level=level.lower(), message=message))
        return events

    def _management_dialog(self, title: str, width: int = 520) -> tuple[QDialog, QVBoxLayout]:
        dialog = QDialog(self)
        dialog.setWindowTitle(title)
        dialog.setModal(True)
        dialog.setMinimumWidth(width)
        dialog.setStyleSheet(
            "QDialog { background: #0b1422; color: #eaf1ff; }"
            "QLabel { color: #dce7f8; background: transparent; }"
            "QLineEdit, QComboBox { background: #111d2d; border: 1px solid rgba(255,255,255,0.12); "
            "border-radius: 10px; padding: 10px 12px; color: #f3f7ff; font-size: 13px; }"
            "QComboBox QAbstractItemView { background: #111d2d; color: #eaf1ff; selection-background-color: #1b56d8; }"
            "QPushButton { background: rgba(255,255,255,0.06); border: 1px solid rgba(255,255,255,0.12); "
            "border-radius: 10px; padding: 9px 14px; color: #eaf1ff; font-weight: 700; }"
            "QPushButton:hover { background: rgba(255,255,255,0.11); }"
            "QPushButton#PrimaryDialogButton { background: #1b56d8; border-color: #3d78f0; color: #ffffff; }"
        )
        layout = QVBoxLayout(dialog)
        layout.setContentsMargins(22, 22, 22, 22)
        layout.setSpacing(12)
        return dialog, layout

    def _dialog_field(self, layout: QVBoxLayout, label_text: str, value: str = "", placeholder: str = "") -> QLineEdit:
        label = QLabel(label_text)
        label.setObjectName("Caption")
        field = QLineEdit(value)
        field.setPlaceholderText(placeholder)
        layout.addWidget(label)
        layout.addWidget(field)
        return field

    def _dialog_actions(self, layout: QVBoxLayout, dialog: QDialog, save_text: str) -> QPushButton:
        row = QHBoxLayout()
        row.addStretch(1)
        cancel = QPushButton(self._t("common.cancel"))
        cancel.clicked.connect(dialog.reject)
        save = QPushButton(save_text)
        save.setObjectName("PrimaryDialogButton")
        row.addWidget(cancel)
        row.addWidget(save)
        layout.addLayout(row)
        return save

    def _table_action_widget(self, on_edit, on_delete) -> QWidget:
        container = QWidget()
        row = QHBoxLayout(container)
        row.setContentsMargins(4, 3, 4, 3)
        row.setSpacing(6)
        edit = QPushButton(self._t("common.edit"))
        edit.setFixedWidth(68)
        edit.setCursor(Qt.PointingHandCursor)
        edit.setStyleSheet(
            "QPushButton { background: rgba(77,167,255,0.12); border: 1px solid rgba(77,167,255,0.30); "
            "border-radius: 8px; padding: 6px 10px; color: #72b8ff; font-size: 11px; font-weight: 700; }"
        )
        edit.clicked.connect(on_edit)
        delete = QPushButton(self._t("common.delete"))
        delete.setFixedWidth(68)
        delete.setCursor(Qt.PointingHandCursor)
        delete.setStyleSheet(
            "QPushButton { background: rgba(255,93,93,0.10); border: 1px solid rgba(255,93,93,0.28); "
            "border-radius: 8px; padding: 6px 10px; color: #ff8b8b; font-size: 11px; font-weight: 700; }"
        )
        delete.clicked.connect(on_delete)
        row.addWidget(edit)
        row.addWidget(delete)
        row.setAlignment(Qt.AlignCenter)
        return container

    def _mt5_account_action_widget(self, account: MT5AccountConfig) -> QWidget:
        container = QWidget()
        row = QHBoxLayout(container)
        row.setContentsMargins(4, 3, 4, 3)
        row.setSpacing(5)
        actions = [
            (self._t("dashboard.mt5_accounts_open_short"), "#72b8ff", lambda: self._launch_mt5_account(account)),
            (self._t("dashboard.mt5_accounts_active_short"), "#66df8b", lambda: self._set_mt5_account_active(account)),
            (self._t("common.edit"), "#72b8ff", lambda: self._open_mt5_account_dialog(account)),
            (self._t("common.delete"), "#ff8b8b", lambda: self._delete_mt5_account(account)),
        ]
        for text, color, callback in actions:
            button = QPushButton(text)
            button.setFixedWidth(62)
            button.setCursor(Qt.PointingHandCursor)
            button.setStyleSheet(
                f"QPushButton {{ background: rgba(77,167,255,0.08); border: 1px solid {color}; "
                f"border-radius: 8px; padding: 6px 7px; color: {color}; font-size: 10px; font-weight: 700; }}"
            )
            button.clicked.connect(lambda _checked=False, handler=callback: handler())
            row.addWidget(button)
        row.setAlignment(Qt.AlignCenter)
        return container

    @staticmethod
    def _centered_cell_widget(widget: QWidget) -> QWidget:
        container = QWidget()
        row = QHBoxLayout(container)
        row.setContentsMargins(4, 2, 4, 2)
        row.addStretch(1)
        row.addWidget(widget)
        row.addStretch(1)
        return container

    def _configure_management_table(
        self,
        table: QTableWidget,
        *,
        stretch_columns: tuple[int, ...],
        fixed_widths: dict[int, int],
    ) -> None:
        header = table.horizontalHeader()
        header.setStretchLastSection(False)
        header.setMinimumSectionSize(58)
        header.setFixedHeight(42)
        for column in range(table.columnCount()):
            if column in stretch_columns:
                header.setSectionResizeMode(column, QHeaderView.ResizeMode.Stretch)
            elif column in fixed_widths:
                header.setSectionResizeMode(column, QHeaderView.ResizeMode.Fixed)
                table.setColumnWidth(column, fixed_widths[column])
            else:
                header.setSectionResizeMode(column, QHeaderView.ResizeMode.Interactive)
        table.verticalHeader().setDefaultSectionSize(48)
        table.setWordWrap(False)
        table.setTextElideMode(Qt.ElideMiddle)
        table.setMinimumHeight(190)
        table.setStyleSheet(
            table.styleSheet()
            + "QTableWidget::item { padding: 7px 9px; border-bottom: 1px solid rgba(255,255,255,0.055); }"
            + "QTableWidget::item:selected { background: rgba(45,105,210,0.28); color: #ffffff; }"
        )

    @staticmethod
    def _compact_timestamp(value: str) -> str:
        text = str(value or "").replace("T", " ")
        return text[:16] if len(text) >= 16 else text

    @staticmethod
    def _fit_management_table_height(table: QTableWidget, row_count: int) -> None:
        visible_rows = max(1, min(row_count, 7))
        height = 50 + visible_rows * 48
        table.setMinimumHeight(height)
        table.setMaximumHeight(height)

    def _confirm_delete(self, item_name: str) -> bool:
        answer = QMessageBox.question(
            self,
            self._t("common.delete_confirm_title"),
            self._t("common.delete_confirm_message", item=item_name),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        return answer == QMessageBox.StandardButton.Yes

    def _build_settings_panel(self) -> QWidget:
        panel = QFrame()
        panel.setObjectName("Panel")
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(20, 20, 20, 20)
        layout.setSpacing(18)

        title = QLabel(self._t("dashboard.section_settings"))
        title.setStyleSheet("font-size: 20px; font-weight: 700; color: #f7fbff;")
        subtitle = QLabel(self._t("dashboard.section_settings_subtitle"))
        subtitle.setObjectName("Caption")
        subtitle.setWordWrap(True)
        layout.addWidget(title)
        layout.addWidget(subtitle)
        if self._is_user():
            layout.addWidget(self._build_user_mt5_settings_card())
        layout.addWidget(self._build_mapping_management_card())
        layout.addWidget(self._build_telegram_management_card())
        return panel

    def _build_mapping_management_card(self) -> QWidget:
        card = QFrame()
        card.setObjectName("Card")
        layout = QVBoxLayout(card)
        layout.setContentsMargins(18, 18, 18, 18)
        layout.setSpacing(12)

        toolbar = QHBoxLayout()
        title = QLabel(self._t("settings.mappings_title"))
        title.setObjectName("Headline")
        add = QPushButton(self._t("common.add"))
        add.setObjectName("TopButton")
        add.clicked.connect(lambda: self._open_mapping_dialog())
        toolbar.addWidget(title)
        toolbar.addStretch(1)
        toolbar.addWidget(add)
        layout.addLayout(toolbar)

        context = QLabel(
            self._t("settings.mapping_all_context")
            if self._is_admin()
            else self._symbol_mapping_context_text()
        )
        context.setStyleSheet("color: #72b8ff; font-size: 12px; font-weight: 700;")
        self.mapping_context_label = context
        layout.addWidget(context)

        self.mapping_status_label = QLabel("")
        self.mapping_status_label.setObjectName("Caption")
        layout.addWidget(self.mapping_status_label)

        table = QTableWidget(0, 5)
        table.setHorizontalHeaderLabels([
            self._t("settings.mapping_column_account"), self._t("settings.column_signal"),
            self._t("settings.column_broker"), self._t("settings.column_updated"),
            self._t("common.actions"),
        ])
        self.mapping_table = table
        self._fill_table(table, [], "mapping")
        self._configure_management_table(
            table,
            stretch_columns=(0, 1, 2),
            fixed_widths={3: 160, 4: 164},
        )
        self._refresh_mapping_table()
        layout.addWidget(table)
        return card

    def _build_telegram_management_card(self) -> QWidget:
        card = QFrame()
        card.setObjectName("Card")
        layout = QVBoxLayout(card)
        layout.setContentsMargins(18, 18, 18, 18)
        layout.setSpacing(12)

        toolbar = QHBoxLayout()
        title = QLabel(self._t("settings.telegram_configs_title"))
        title.setObjectName("Headline")
        refresh = QPushButton(self._t("settings.telegram_refresh_button"))
        refresh.setObjectName("TopButton")
        refresh.clicked.connect(self._refresh_telegram_dialogs)
        add = QPushButton(self._t("common.add"))
        add.setObjectName("TopButton")
        add.clicked.connect(lambda: self._open_telegram_config_dialog())
        toolbar.addWidget(title)
        toolbar.addStretch(1)
        toolbar.addWidget(refresh)
        toolbar.addWidget(add)
        layout.addLayout(toolbar)

        self.telegram_config_status_label = QLabel(self._t("settings.telegram_status_loading"))
        self.telegram_config_status_label.setObjectName("Caption")
        layout.addWidget(self.telegram_config_status_label)

        table = QTableWidget(0, 5)
        table.setHorizontalHeaderLabels([
            self._t("settings.telegram_column_channel"), self._t("settings.telegram_column_channel_id"),
            self._t("settings.telegram_column_topic"), self._t("settings.column_updated"),
            self._t("common.actions"),
        ])
        self.telegram_config_table = table
        self._fill_table(table, [], "telegram_config")
        self._configure_management_table(
            table,
            stretch_columns=(0,),
            fixed_widths={1: 170, 2: 90, 3: 160, 4: 164},
        )
        layout.addWidget(table)
        self._refresh_telegram_source_table()
        self._refresh_telegram_dialogs()
        return card

    def _build_settings_panel_legacy(self) -> QWidget:
        panel = QFrame()
        panel.setObjectName("Panel")
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(20, 20, 20, 20)
        layout.setSpacing(18)

        title = QLabel(self._t("dashboard.section_settings"))
        title.setStyleSheet("font-size: 20px; font-weight: 700; color: #f7fbff;")
        subtitle = QLabel(self._t("dashboard.section_settings_subtitle"))
        subtitle.setObjectName("Caption")
        subtitle.setWordWrap(True)
        layout.addWidget(title)
        layout.addWidget(subtitle)

        if self._is_user():
            layout.addWidget(self._build_user_mt5_settings_card())

        form_card = QFrame()
        form_card.setObjectName("Card")
        form_layout = QVBoxLayout(form_card)
        form_layout.setContentsMargins(18, 18, 18, 18)
        form_layout.setSpacing(14)

        form_title = QLabel(self._t("settings.title"))
        form_title.setObjectName("Headline")
        form_subtitle = QLabel(self._t("settings.subtitle"))
        form_subtitle.setObjectName("Caption")
        form_subtitle.setWordWrap(True)
        form_layout.addWidget(form_title)
        form_layout.addWidget(form_subtitle)
        if self._is_admin():
            account_row = QVBoxLayout()
            account_row.setSpacing(6)
            account_label = QLabel(self._t("settings.mapping_account"))
            account_label.setObjectName("Caption")
            account_selector = QComboBox()
            account_selector.setMinimumWidth(260)
            account_selector.setStyleSheet(
                "QComboBox { background: rgba(255,255,255,0.03); border: 1px solid rgba(255,255,255,0.08); "
                "border-radius: 12px; padding: 10px 12px; color: #f3f7ff; font-size: 13px; font-weight: 600; }"
                "QComboBox QAbstractItemView { background: #0b1422; color: #eaf1ff; selection-background-color: #1b56d8; }"
            )
            self.mapping_account_selector = account_selector
            account_row.addWidget(account_label)
            account_row.addWidget(account_selector)
            form_layout.addLayout(account_row)
            self._refresh_mapping_account_selector()
            account_selector.currentIndexChanged.connect(self._on_mapping_account_selector_changed)
        mapping_context = QLabel(self._symbol_mapping_context_text())
        mapping_context.setStyleSheet(
            "background: rgba(77,167,255,0.10); border: 1px solid rgba(77,167,255,0.28); "
            "border-radius: 10px; padding: 9px 12px; color: #72b8ff; font-size: 12px; font-weight: 700;"
        )
        mapping_context.setWordWrap(True)
        self.mapping_context_label = mapping_context
        form_layout.addWidget(mapping_context)

        fields_row = QHBoxLayout()
        fields_row.setSpacing(12)
        signal_col = QVBoxLayout()
        signal_col.setSpacing(6)
        signal_label = QLabel(self._t("settings.signal_symbol"))
        signal_label.setObjectName("Caption")
        signal_input = QLineEdit()
        signal_input.setPlaceholderText("XAUUSD / GOLD")
        signal_input.setStyleSheet(
            "QLineEdit { background: rgba(255,255,255,0.03); border: 1px solid rgba(255,255,255,0.08); "
            "border-radius: 12px; padding: 12px 14px; color: #f3f7ff; font-size: 13px; }"
        )
        self.mapping_signal_input = signal_input
        signal_col.addWidget(signal_label)
        signal_col.addWidget(signal_input)
        fields_row.addLayout(signal_col, 1)

        broker_col = QVBoxLayout()
        broker_col.setSpacing(6)
        broker_label = QLabel(self._t("settings.broker_symbol"))
        broker_label.setObjectName("Caption")
        broker_input = QLineEdit()
        broker_input.setPlaceholderText("XAUUSDm")
        broker_input.setStyleSheet(
            "QLineEdit { background: rgba(255,255,255,0.03); border: 1px solid rgba(255,255,255,0.08); "
            "border-radius: 12px; padding: 12px 14px; color: #f3f7ff; font-size: 13px; }"
        )
        self.mapping_broker_input = broker_input
        broker_col.addWidget(broker_label)
        broker_col.addWidget(broker_input)
        fields_row.addLayout(broker_col, 1)
        form_layout.addLayout(fields_row)

        action_row = QHBoxLayout()
        action_row.setSpacing(12)
        add_button = QPushButton(self._t("settings.add_button"))
        add_button.setObjectName("TopButton")
        add_button.clicked.connect(self._save_symbol_mapping)
        action_row.addWidget(add_button, 0, Qt.AlignLeft)
        action_row.addStretch(1)
        form_layout.addLayout(action_row)

        self.mapping_status_label = QLabel(self._t("settings.status_ready"))
        self.mapping_status_label.setObjectName("Caption")
        self.mapping_status_label.setWordWrap(True)
        form_layout.addWidget(self.mapping_status_label)
        layout.addWidget(form_card)

        table_card = QFrame()
        table_card.setObjectName("Card")
        table_layout = QVBoxLayout(table_card)
        table_layout.setContentsMargins(18, 18, 18, 18)
        table_layout.setSpacing(12)
        table_title = QLabel(self._t("settings.mappings_title"))
        table_title.setObjectName("Headline")
        table_layout.addWidget(table_title)

        table = QTableWidget(0, 3)
        table.setHorizontalHeaderLabels(
            [
                self._t("settings.column_signal"),
                self._t("settings.column_broker"),
                self._t("settings.column_updated"),
            ]
        )
        self.mapping_table = table
        self._fill_table(table, [], "mapping")
        self._refresh_mapping_table()
        table_layout.addWidget(table)
        layout.addWidget(table_card)

        telegram_card = QFrame()
        telegram_card.setObjectName("Card")
        telegram_layout = QVBoxLayout(telegram_card)
        telegram_layout.setContentsMargins(18, 18, 18, 18)
        telegram_layout.setSpacing(12)

        telegram_title = QLabel(self._t("settings.telegram_configs_title"))
        telegram_title.setObjectName("Headline")
        telegram_subtitle = QLabel(self._t("settings.telegram_configs_subtitle"))
        telegram_subtitle.setObjectName("Caption")
        telegram_subtitle.setWordWrap(True)
        telegram_layout.addWidget(telegram_title)
        telegram_layout.addWidget(telegram_subtitle)

        telegram_fields = QHBoxLayout()
        telegram_fields.setSpacing(12)

        channel_col = QVBoxLayout()
        channel_col.setSpacing(6)
        channel_label = QLabel(self._t("settings.telegram_channel"))
        channel_label.setObjectName("Caption")
        channel_combo = QComboBox()
        channel_combo.setStyleSheet(
            "QComboBox { background: rgba(255,255,255,0.03); border: 1px solid rgba(255,255,255,0.08); "
            "border-radius: 12px; padding: 10px 12px; color: #f3f7ff; font-size: 13px; }"
            "QComboBox QAbstractItemView { background: #0b1422; color: #eaf1ff; selection-background-color: #1b56d8; }"
        )
        self.telegram_channel_combo = channel_combo
        channel_col.addWidget(channel_label)
        channel_col.addWidget(channel_combo)
        telegram_fields.addLayout(channel_col, 2)

        topic_col = QVBoxLayout()
        topic_col.setSpacing(6)
        topic_label = QLabel(self._t("settings.telegram_topic"))
        topic_label.setObjectName("Caption")
        topic_input = QLineEdit()
        topic_input.setPlaceholderText(self._t("settings.telegram_topic_placeholder"))
        topic_input.setStyleSheet(
            "QLineEdit { background: rgba(255,255,255,0.03); border: 1px solid rgba(255,255,255,0.08); "
            "border-radius: 12px; padding: 12px 14px; color: #f3f7ff; font-size: 13px; }"
        )
        self.telegram_topic_input = topic_input
        topic_col.addWidget(topic_label)
        topic_col.addWidget(topic_input)
        telegram_fields.addLayout(topic_col, 1)
        telegram_layout.addLayout(telegram_fields)

        telegram_actions = QHBoxLayout()
        telegram_actions.setSpacing(12)
        load_button = QPushButton(self._t("settings.telegram_refresh_button"))
        load_button.setObjectName("TopButton")
        load_button.clicked.connect(self._refresh_telegram_dialogs)
        telegram_actions.addWidget(load_button, 0, Qt.AlignLeft)

        add_config_button = QPushButton(self._t("settings.telegram_add_button"))
        add_config_button.setObjectName("TopButton")
        add_config_button.clicked.connect(self._save_telegram_source_config)
        telegram_actions.addWidget(add_config_button, 0, Qt.AlignLeft)

        delete_config_button = QPushButton(self._t("settings.telegram_delete_button"))
        delete_config_button.setObjectName("TopButton")
        delete_config_button.clicked.connect(self._delete_selected_telegram_source_config)
        telegram_actions.addWidget(delete_config_button, 0, Qt.AlignLeft)
        telegram_actions.addStretch(1)
        telegram_layout.addLayout(telegram_actions)

        self.telegram_config_status_label = QLabel(self._t("settings.telegram_status_ready"))
        self.telegram_config_status_label.setObjectName("Caption")
        self.telegram_config_status_label.setWordWrap(True)
        telegram_layout.addWidget(self.telegram_config_status_label)

        telegram_table = QTableWidget(0, 4)
        telegram_table.setHorizontalHeaderLabels(
            [
                self._t("settings.telegram_column_channel"),
                self._t("settings.telegram_column_channel_id"),
                self._t("settings.telegram_column_topic"),
                self._t("settings.column_updated"),
            ]
        )
        self.telegram_config_table = telegram_table
        self._fill_table(telegram_table, [], "telegram_config")
        telegram_layout.addWidget(telegram_table)
        layout.addWidget(telegram_card)

        self._refresh_telegram_source_table()
        self._refresh_telegram_dialogs()
        return panel

    def _build_user_mt5_settings_card(self) -> QWidget:
        card = QFrame()
        card.setObjectName("Card")
        layout = QVBoxLayout(card)
        layout.setContentsMargins(18, 18, 18, 18)
        layout.setSpacing(14)

        title = QLabel(self._t("settings.user_mt5_title"))
        title.setObjectName("Headline")
        subtitle = QLabel(self._t("settings.user_mt5_subtitle"))
        subtitle.setObjectName("Caption")
        subtitle.setWordWrap(True)
        layout.addWidget(title)
        layout.addWidget(subtitle)

        path_label = QLabel(self._t("settings.user_mt5_path"))
        path_label.setObjectName("Caption")
        path_input = QLineEdit(self.user_mt5_terminal_path)
        path_input.setPlaceholderText("D:/MetaTrader 5/terminal64.exe")
        path_input.setStyleSheet(
            "QLineEdit { background: rgba(255,255,255,0.03); border: 1px solid rgba(255,255,255,0.08); "
            "border-radius: 12px; padding: 12px 14px; color: #f3f7ff; font-size: 13px; }"
        )
        self.user_mt5_path_input = path_input
        layout.addWidget(path_label)
        layout.addWidget(path_input)

        lot_label = QLabel(self._t("settings.default_lot"))
        lot_label.setObjectName("Caption")
        lot_input = QLineEdit(f"{self.user_mt5_default_lot:g}")
        lot_input.setPlaceholderText("0.01")
        lot_input.setStyleSheet(
            "QLineEdit { background: rgba(255,255,255,0.03); border: 1px solid rgba(255,255,255,0.08); "
            "border-radius: 12px; padding: 12px 14px; color: #f3f7ff; font-size: 13px; }"
        )
        self.user_mt5_lot_input = lot_input
        layout.addWidget(lot_label)
        layout.addWidget(lot_input)

        actions = QHBoxLayout()
        actions.setSpacing(12)
        browse_button = QPushButton(self._t("settings.user_mt5_browse"))
        browse_button.setObjectName("TopButton")
        browse_button.clicked.connect(self._browse_user_mt5_path)
        actions.addWidget(browse_button)

        save_button = QPushButton(self._t("settings.user_mt5_save"))
        save_button.setObjectName("TopButton")
        save_button.clicked.connect(self._save_user_mt5_path)
        actions.addWidget(save_button)
        actions.addStretch(1)
        layout.addLayout(actions)

        status = QLabel(self._t("settings.user_mt5_ready"))
        status.setObjectName("Caption")
        status.setWordWrap(True)
        self.user_mt5_status_label = status
        layout.addWidget(status)
        return card

    def _browse_user_mt5_path(self) -> None:
        if not self._is_user():
            return
        initial_dir = ""
        if self.user_mt5_terminal_path:
            initial_dir = str(Path(self.user_mt5_terminal_path).parent)
        selected_path, _ = QFileDialog.getOpenFileName(
            self,
            self._t("mt5.file_dialog_title"),
            initial_dir,
            "MT5 Terminal (terminal.exe terminal64.exe);;Executable (*.exe);;All Files (*.*)",
        )
        if not selected_path:
            return
        path_input = self._widget_ref("user_mt5_path_input")
        if path_input is not None:
            path_input.setText(selected_path)

    def _save_user_mt5_path(self) -> None:
        if not self._is_user():
            return
        path_input = self._widget_ref("user_mt5_path_input")
        lot_input = self._widget_ref("user_mt5_lot_input")
        status_label = self._widget_ref("user_mt5_status_label")
        terminal_path = path_input.text().strip() if path_input is not None else ""
        try:
            default_lot = self._parse_lot_input(lot_input.text() if lot_input is not None else "")
        except ValueError as exc:
            if status_label is not None:
                status_label.setText(str(exc))
            return

        try:
            validated_path = self.mt5_launcher.launch_minimized(terminal_path)
        except MT5LauncherError as exc:
            if status_label is not None:
                status_label.setText(str(exc))
            return

        normalized_path = str(validated_path)
        self.user_mt5_terminal_path = normalized_path
        self.user_mt5_default_lot = default_lot
        self.context["mt5_terminal_path"] = normalized_path
        self.context["selected_mt5_account_key"] = ""
        self.selected_mt5_account_key = ""
        self._save_app_state(mt5_terminal_path=normalized_path, mt5_default_lot=default_lot)

        self.account_snapshot = None
        self.current_positions = []
        self.mt5_ping_ms = None
        self.last_balance_sync_date = None
        self.last_balance_sync_attempt_date = None
        self._refresh_metrics_panel()
        self._refresh_positions_table()
        self._load_daily_pl_history()
        self._refresh_mt5_state()
        QTimer.singleShot(1500, self._refresh_mt5_state)

        if status_label is not None:
            status_label.setText(self._t("settings.user_mt5_saved", path=normalized_path))
        self._append_log(self._make_log("success", self._t("settings.user_mt5_log_saved", path=normalized_path)))

    def _save_symbol_mapping(self) -> None:
        signal_input = self._widget_ref("mapping_signal_input")
        broker_input = self._widget_ref("mapping_broker_input")
        status_label = self._widget_ref("mapping_status_label")
        signal_symbol = signal_input.text().strip() if signal_input is not None else ""
        broker_symbol = broker_input.text().strip() if broker_input is not None else ""
        scope_key = self._current_symbol_mapping_scope()
        if not scope_key:
            if status_label is not None:
                status_label.setText(self._t("settings.scope_select_account"))
            return
        if not signal_symbol or not broker_symbol:
            if status_label is not None:
                status_label.setText(self._t("settings.status_invalid"))
            return

        saved = self.symbol_mapping_service.upsert_mapping(scope_key, signal_symbol, broker_symbol)
        if signal_input is not None:
            signal_input.clear()
        if broker_input is not None:
            broker_input.clear()
        if status_label is not None:
            status_label.setText(
                self._t(
                    "settings.status_saved",
                    signal_symbol=saved.signal_symbol,
                    broker_symbol=saved.broker_symbol,
                )
            )
        self._refresh_mapping_table()

    def _mapping_scope_options(self) -> list[tuple[str, str]]:
        if not self._is_admin():
            return [(self._t("settings.scope_user_account"), SymbolMappingService.USER_SCOPE)]
        self._reload_mt5_accounts()
        return [
            (account.display_name, SymbolMappingService.account_scope(account.account_key))
            for account in self.mt5_accounts
        ]

    def _mapping_scope_label(self, scope_key: str) -> str:
        if scope_key == SymbolMappingService.USER_SCOPE:
            return self._t("settings.scope_user_short")
        for label, option_scope in self._mapping_scope_options():
            if option_scope == scope_key:
                return label
        return scope_key

    def _open_mapping_dialog(self, mapping: SymbolMapping | None = None) -> None:
        scope_options = self._mapping_scope_options()
        if not scope_options:
            QMessageBox.warning(self, self._t("settings.title"), self._t("settings.scope_select_account"))
            return

        dialog, layout = self._management_dialog(
            self._t("settings.mapping_edit_title") if mapping else self._t("settings.mapping_add_title")
        )
        account_label = QLabel(self._t("settings.mapping_account"))
        account_combo = QComboBox()
        for label, option_scope in scope_options:
            account_combo.addItem(label, option_scope)
            if mapping is not None and mapping.scope_key == option_scope:
                account_combo.setCurrentIndex(account_combo.count() - 1)
        layout.addWidget(account_label)
        layout.addWidget(account_combo)
        signal_input = self._dialog_field(
            layout,
            self._t("settings.signal_symbol"),
            mapping.signal_symbol if mapping else "",
            "XAUUSD / GOLD",
        )
        broker_input = self._dialog_field(
            layout,
            self._t("settings.broker_symbol"),
            mapping.broker_symbol if mapping else "",
            "XAUUSDm",
        )
        error = QLabel("")
        error.setStyleSheet("color: #ff8b8b;")
        layout.addWidget(error)
        save = self._dialog_actions(layout, dialog, self._t("common.save"))

        def persist() -> None:
            signal_symbol = signal_input.text().strip()
            broker_symbol = broker_input.text().strip()
            if not signal_symbol or not broker_symbol:
                error.setText(self._t("settings.status_invalid"))
                return
            scope_key = str(account_combo.currentData() or "").strip()
            if not scope_key:
                error.setText(self._t("settings.scope_select_account"))
                return
            saved = self.symbol_mapping_service.upsert_mapping(scope_key, signal_symbol, broker_symbol)
            if mapping is not None and (
                mapping.scope_key != scope_key
                or mapping.signal_symbol.strip().upper() != saved.signal_symbol.strip().upper()
            ):
                self.symbol_mapping_service.delete_mapping(mapping.scope_key, mapping.signal_symbol)
            status = self._widget_ref("mapping_status_label")
            if status is not None:
                status.setText(self._t("settings.status_saved", signal_symbol=saved.signal_symbol, broker_symbol=saved.broker_symbol))
            dialog.accept()
            self._refresh_mapping_table()

        save.clicked.connect(persist)
        dialog.exec()

    def _delete_mapping(self, mapping: SymbolMapping) -> None:
        if not self._confirm_delete(f"{mapping.signal_symbol} -> {mapping.broker_symbol}"):
            return
        self.symbol_mapping_service.delete_mapping(mapping.scope_key, mapping.signal_symbol)
        self._refresh_mapping_table()

    def _refresh_mapping_table(self) -> None:
        table = self._widget_ref("mapping_table")
        if table is None:
            return
        mappings = (
            self.symbol_mapping_service.list_all_mappings()
            if self._is_admin()
            else self.symbol_mapping_service.list_mappings(SymbolMappingService.USER_SCOPE)
        )
        scope_labels = {scope: label for label, scope in self._mapping_scope_options()}
        scope_labels[SymbolMappingService.USER_SCOPE] = self._t("settings.scope_user_short")
        table.clearContents()
        table.setRowCount(len(mappings))
        for row_index, mapping in enumerate(mappings):
            table.setItem(row_index, 0, QTableWidgetItem(scope_labels.get(mapping.scope_key, mapping.scope_key)))
            table.setItem(row_index, 1, QTableWidgetItem(mapping.signal_symbol))
            table.setItem(row_index, 2, QTableWidgetItem(mapping.broker_symbol))
            table.setItem(row_index, 3, QTableWidgetItem(self._compact_timestamp(mapping.updated_at)))
            table.setCellWidget(
                row_index,
                4,
                self._table_action_widget(
                    lambda _checked=False, item=mapping: self._open_mapping_dialog(item),
                    lambda _checked=False, item=mapping: self._delete_mapping(item),
                ),
            )
        self._fit_management_table_height(table, len(mappings))

    def _current_symbol_mapping_scope(self) -> str:
        if self._is_admin():
            account = self._selected_mt5_account()
            if account is None:
                return ""
            return SymbolMappingService.account_scope(account.account_key)
        return SymbolMappingService.USER_SCOPE

    def _symbol_mapping_context_text(self) -> str:
        if self._is_admin():
            account = self._selected_mt5_account()
            if account is None:
                return self._t("settings.scope_select_account")
            return self._t("settings.scope_admin_account", account=account.display_name)
        return self._t("settings.scope_user_account")

    def _refresh_symbol_mapping_context(self) -> None:
        self._refresh_mapping_account_selector()
        context_label = self._widget_ref("mapping_context_label")
        if context_label is not None:
            context_label.setText(
                self._t("settings.mapping_all_context")
                if self._is_admin()
                else self._symbol_mapping_context_text()
            )
        self._refresh_mapping_table()

    def _refresh_mapping_account_selector(self) -> None:
        selector = self._widget_ref("mapping_account_selector")
        if selector is None:
            return

        self._reload_mt5_accounts()
        selector.blockSignals(True)
        selector.clear()
        if not self.mt5_accounts:
            selector.addItem(self._t("settings.mapping_account_empty"), "")
            selector.setEnabled(False)
        else:
            selector.setEnabled(True)
            for account in self.mt5_accounts:
                selector.addItem(account.display_name, account.account_key)

            selected_key = self.selected_mt5_account_key
            for index in range(selector.count()):
                if selector.itemData(index) == selected_key:
                    selector.setCurrentIndex(index)
                    break
        selector.blockSignals(False)

    def _on_mapping_account_selector_changed(self, index: int) -> None:
        selector = self._widget_ref("mapping_account_selector")
        if selector is None or index < 0:
            return

        account_key = str(selector.itemData(index) or "").strip()
        if not account_key or account_key == self.selected_mt5_account_key:
            return

        selected = self.mt5_account_service.set_active(account_key)
        if selected is None:
            return

        self._reload_mt5_accounts()
        self._apply_selected_mt5_account(selected, persist=True, refresh_runtime=True)
        self._refresh_mt5_account_selector()
        self._refresh_symbol_mapping_context()
        self._append_log(self._make_log("info", self._t("dashboard.mt5_accounts_switched", account=selected.display_name)))

    def _refresh_telegram_dialogs(self) -> None:
        status_label = self._widget_ref("telegram_config_status_label")
        phone = str(self.context.get("telegram_phone") or "").strip()
        if not phone:
            if status_label is not None:
                status_label.setText(self._t("settings.telegram_status_no_phone"))
            return

        if status_label is not None:
            status_label.setText(self._t("settings.telegram_status_loading"))

        future = self.runtime_executor.submit(self.telegram_dialogs_service.list_channels_and_groups, phone)
        future.add_done_callback(lambda completed: self.runtime_result_queue.put(("telegram_dialogs", None, completed)))

    def _after_telegram_dialogs_loaded(self, future: Future) -> None:
        status_label = self._widget_ref("telegram_config_status_label")
        combo = self._widget_ref("telegram_channel_combo")

        try:
            dialogs = future.result()
        except Exception as exc:
            if status_label is not None:
                status_label.setText(self._t("settings.telegram_status_load_failed", error=exc))
            return

        self.telegram_dialog_options = dialogs
        if combo is not None:
            desired_channel_id = combo.property("desired_channel_id")
            combo.clear()
            for item in dialogs:
                username = f" @{item.username}" if item.username else ""
                combo.addItem(f"{item.title}{username}", item.channel_id)
            if desired_channel_id is not None:
                for index in range(combo.count()):
                    if int(combo.itemData(index)) == int(desired_channel_id):
                        combo.setCurrentIndex(index)
                        break

        if status_label is not None:
            status_label.setText(self._t("settings.telegram_status_loaded", count=len(dialogs)))

    def _open_telegram_config_dialog(self, config: TelegramSourceConfig | None = None) -> None:
        if not self.telegram_dialog_options and config is None:
            self._refresh_telegram_dialogs()
            QMessageBox.information(
                self,
                self._t("settings.telegram_configs_title"),
                self._t("settings.telegram_wait_for_channels"),
            )
            return

        dialog, layout = self._management_dialog(
            self._t("settings.telegram_edit_title") if config else self._t("settings.telegram_add_title")
        )
        channel_label = QLabel(self._t("settings.telegram_channel"))
        combo = QComboBox()
        desired_channel_id = config.channel_id if config else None
        combo.setProperty("desired_channel_id", desired_channel_id)
        options = list(self.telegram_dialog_options)
        if config is not None and not any(item.channel_id == config.channel_id for item in options):
            options.insert(0, TelegramDialogItem(config.channel_id, config.channel_title, "", "channel"))
        for item in options:
            username = f" @{item.username}" if item.username else ""
            combo.addItem(f"{item.title}{username}", item.channel_id)
            if desired_channel_id is not None and item.channel_id == desired_channel_id:
                combo.setCurrentIndex(combo.count() - 1)
        self.telegram_channel_combo = combo
        layout.addWidget(channel_label)
        layout.addWidget(combo)
        topic_input = self._dialog_field(
            layout,
            self._t("settings.telegram_topic"),
            "" if config is None or config.topic_id is None else str(config.topic_id),
            self._t("settings.telegram_topic_placeholder"),
        )
        error = QLabel("")
        error.setStyleSheet("color: #ff8b8b;")
        layout.addWidget(error)
        save = self._dialog_actions(layout, dialog, self._t("common.save"))

        def persist() -> None:
            index = combo.currentIndex()
            if index < 0:
                error.setText(self._t("settings.telegram_status_need_channel"))
                return
            channel_id = int(combo.itemData(index))
            option = next((item for item in options if item.channel_id == channel_id), None)
            channel_title = option.title if option is not None else combo.currentText().strip()
            topic_raw = topic_input.text().strip()
            try:
                topic_id = int(topic_raw) if topic_raw else None
            except ValueError:
                error.setText(self._t("settings.telegram_status_invalid_topic"))
                return
            saved = self.telegram_source_config_service.upsert_source(channel_id, channel_title, topic_id)
            if config is not None and config.source_key != saved.source_key:
                self.telegram_source_config_service.delete_source(config.source_key)
            status = self._widget_ref("telegram_config_status_label")
            if status is not None:
                status.setText(self._t("settings.telegram_status_saved", channel=saved.channel_title, topic=saved.topic_id or "-"))
            dialog.accept()
            self.telegram_channel_combo = None
            self._refresh_telegram_source_table()
            self._restart_signal_listener_for_config_change()

        save.clicked.connect(persist)
        dialog.finished.connect(lambda _result: setattr(self, "telegram_channel_combo", None))
        dialog.exec()

    def _delete_telegram_config(self, config: TelegramSourceConfig) -> None:
        label = f"{config.channel_title} / {config.topic_id or '-'}"
        if not self._confirm_delete(label):
            return
        self.telegram_source_config_service.delete_source(config.source_key)
        self._refresh_telegram_source_table()
        self._restart_signal_listener_for_config_change()

    def _save_telegram_source_config(self) -> None:
        combo = self._widget_ref("telegram_channel_combo")
        topic_input = self._widget_ref("telegram_topic_input")
        status_label = self._widget_ref("telegram_config_status_label")
        if combo is None or combo.count() == 0:
            if status_label is not None:
                status_label.setText(self._t("settings.telegram_status_need_channel"))
            return

        selected_index = combo.currentIndex()
        if selected_index < 0 or selected_index >= len(self.telegram_dialog_options):
            if status_label is not None:
                status_label.setText(self._t("settings.telegram_status_need_channel"))
            return

        selected = self.telegram_dialog_options[selected_index]
        topic_raw = topic_input.text().strip() if topic_input is not None else ""
        topic_id = None
        if topic_raw:
            try:
                topic_id = int(topic_raw)
            except ValueError:
                if status_label is not None:
                    status_label.setText(self._t("settings.telegram_status_invalid_topic"))
                return

        saved = self.telegram_source_config_service.upsert_source(
            channel_id=selected.channel_id,
            channel_title=selected.title,
            topic_id=topic_id,
        )
        if topic_input is not None:
            topic_input.clear()
        if status_label is not None:
            status_label.setText(
                self._t(
                    "settings.telegram_status_saved",
                    channel=saved.channel_title,
                    topic="-" if saved.topic_id is None else saved.topic_id,
                )
            )
        self._refresh_telegram_source_table()
        self._restart_signal_listener_for_config_change()

    def _delete_selected_telegram_source_config(self) -> None:
        table = self._widget_ref("telegram_config_table")
        status_label = self._widget_ref("telegram_config_status_label")
        if table is None:
            return

        row = table.currentRow()
        if row < 0:
            if status_label is not None:
                status_label.setText(self._t("settings.telegram_status_select_delete"))
            return

        source_key_item = table.item(row, 1)
        if source_key_item is None:
            return

        source_key = source_key_item.data(Qt.UserRole)
        if not source_key:
            return

        self.telegram_source_config_service.delete_source(str(source_key))
        if status_label is not None:
            status_label.setText(self._t("settings.telegram_status_deleted"))
        self._refresh_telegram_source_table()
        self._restart_signal_listener_for_config_change()

    def _refresh_telegram_source_table(self) -> None:
        table = self._widget_ref("telegram_config_table")
        if table is None:
            return

        configs = self.telegram_source_config_service.list_sources()
        table.clearContents()
        table.setRowCount(len(configs))

        for row_index, config in enumerate(configs):
            channel_item = QTableWidgetItem(config.channel_title)
            channel_id_item = QTableWidgetItem(str(config.channel_id))
            channel_id_item.setData(Qt.UserRole, config.source_key)
            topic_item = QTableWidgetItem("-" if config.topic_id is None else str(config.topic_id))
            updated_item = QTableWidgetItem(self._compact_timestamp(config.updated_at))

            table.setItem(row_index, 0, channel_item)
            table.setItem(row_index, 1, channel_id_item)
            table.setItem(row_index, 2, topic_item)
            table.setItem(row_index, 3, updated_item)
            table.setCellWidget(
                row_index,
                4,
                self._table_action_widget(
                    lambda _checked=False, item=config: self._open_telegram_config_dialog(item),
                    lambda _checked=False, item=config: self._delete_telegram_config(item),
                ),
            )
        self._fit_management_table_height(table, len(configs))

    def _restart_signal_listener_for_config_change(self) -> None:
        if self.signal_listener is None:
            return
        if not self.auto_trading_enabled:
            return
        try:
            self.signal_listener.stop()
            self.signal_listener.start()
            self._append_log(self._make_log("info", self._t("settings.telegram_status_listener_reloaded")))
        except Exception as exc:
            self._append_log(self._make_log("warning", str(exc)))

    def _build_topbar(self) -> QWidget:
        shell = QWidget()
        row = QHBoxLayout(shell)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(12)

        left = QHBoxLayout()
        menu_button = QPushButton()
        menu_button.setObjectName("WindowButton")
        menu_button.setCursor(Qt.PointingHandCursor)
        menu_button.setIcon(fluent_icon("menu", color="#e6eefb"))
        menu_button.setIconSize(QSize(20, 20))
        menu_button.clicked.connect(self._toggle_sidebar)
        left.addWidget(menu_button)

        titles = QVBoxLayout()
        title = QLabel(self._topbar_title())
        title.setStyleSheet("font-size: 20px; font-weight: 700; color: #f6fbff;")
        subtitle = QLabel(self._topbar_subtitle())
        subtitle.setObjectName("Caption")
        titles.addWidget(title)
        titles.addWidget(subtitle)
        left.addLayout(titles)
        left.addStretch(1)
        row.addLayout(left, 1)

        right = QHBoxLayout()
        right.setSpacing(10)
        if self._is_admin():
            selector = QComboBox()
            selector.setMinimumWidth(220)
            selector.setStyleSheet(
                "QComboBox { background: rgba(255,255,255,0.04); border: 1px solid rgba(255,255,255,0.08); "
                "border-radius: 12px; padding: 10px 12px; color: #f3f7ff; font-size: 12px; font-weight: 600; }"
                "QComboBox QAbstractItemView { background: #0b1422; color: #eaf1ff; selection-background-color: #1b56d8; }"
            )
            self.mt5_account_selector = selector
            self._refresh_mt5_account_selector()
            selector.currentIndexChanged.connect(self._on_mt5_selector_changed)
            right.addWidget(selector)
        right.addWidget(self._top_chip("language", self.current_language.upper(), "#f44336", command=self._toggle_language))
        auto_chip = self._top_chip("robot", self._t("dashboard.top_auto"), "#17c964", suffix=self._auto_trading_suffix(), command=self._toggle_auto_trading)
        self.auto_trading_chip = auto_chip
        right.addWidget(auto_chip)
        right.addWidget(self._top_chip("settings", self._t("dashboard.top_quick_settings"), "#4da7ff", command=lambda: self._switch_view("settings")))
        row.addLayout(right)
        return shell

    def _auto_trading_suffix(self) -> str:
        return self._t("dashboard.top_on") if self.auto_trading_enabled else self._t("dashboard.top_off")

    def _toggle_sidebar(self) -> None:
        self.sidebar_visible = not self.sidebar_visible
        sidebar = getattr(self, "sidebar_widget", None)
        if sidebar is not None:
            sidebar.setVisible(self.sidebar_visible)

    def _toggle_auto_trading(self) -> None:
        if self.auto_trading_enabled:
            self._stop_auto_trading()
        else:
            self._start_auto_trading()

    def _start_auto_trading(self) -> None:
        self.auto_trading_enabled = True
        if self.signal_listener is None:
            self.signal_listener = TelegramSignalListenerService(
                self.settings,
                self.context.get("telegram_phone", ""),
            )
        self.signal_listener.start()
        self._append_log(self._make_log("info", self._t("dashboard.auto_running")))
        self._update_auto_trading_chip()

    def _stop_auto_trading(self) -> None:
        self.auto_trading_enabled = False
        if self.signal_listener is not None:
            self.signal_listener.stop()
        self._append_log(self._make_log("warning", self._t("dashboard.auto_stopped")))
        self._update_auto_trading_chip()

    def _update_auto_trading_chip(self) -> None:
        chip = self._widget_ref("auto_trading_chip")
        if chip is None:
            return
        chip.setText(f"{self._t('dashboard.top_auto')}   {self._auto_trading_suffix()}")
        if self.auto_trading_enabled:
            chip.setStyleSheet(
                "QPushButton#TopButton { background: rgba(23,201,100,0.14); border: 1px solid rgba(23,201,100,0.35); }"
            )
        else:
            chip.setStyleSheet(
                "QPushButton#TopButton { background: rgba(255,190,85,0.12); border: 1px solid rgba(255,190,85,0.35); }"
            )
        self._update_auto_trading_status_card()

    def _auto_trading_status_text(self) -> str:
        return self._t("dashboard.auto_running") if self.auto_trading_enabled else self._t("dashboard.auto_paused")

    def _auto_trading_detail_text(self) -> str:
        return self._t("dashboard.auto_normal") if self.auto_trading_enabled else self._t("dashboard.auto_stopped")

    def _auto_trading_status_color(self) -> str:
        return "#39d353" if self.auto_trading_enabled else "#ffbe55"

    def _update_auto_trading_status_card(self) -> None:
        status_label = self._widget_ref("auto_trading_card_status_label")
        detail_label = self._widget_ref("auto_trading_card_detail_label")
        if status_label is not None:
            status_label.setText(f"\u25cf {self._auto_trading_status_text()}")
            status_label.setStyleSheet(
                f"color: {self._auto_trading_status_color()}; font-size: 12px; font-weight: 700;"
            )
        if detail_label is not None:
            detail_label.setText(self._auto_trading_detail_text())

    def _topbar_title(self) -> str:
        if self.current_view == "settings":
            return self._t("dashboard.section_settings")
        if self.current_view == "logs":
            return self._t("dashboard.nav_logs")
        if self.current_view == "daily_pl":
            return self._t("dashboard.daily_pl_title")
        if self.current_view == "mt5_accounts":
            return self._t("dashboard.mt5_accounts_title")
        return self._t("dashboard.title")

    def _topbar_subtitle(self) -> str:
        if self.current_view == "settings":
            return self._t("dashboard.section_settings_subtitle")
        if self.current_view == "logs":
            return self._t("dashboard.logs_page_subtitle")
        if self.current_view == "daily_pl":
            return self._t("dashboard.daily_pl_subtitle")
        if self.current_view == "mt5_accounts":
            return self._t("dashboard.mt5_accounts_subtitle")
        return self._t("dashboard.subtitle")

    def _refresh_mt5_account_selector(self) -> None:
        selector = self._widget_ref("mt5_account_selector")
        if selector is None:
            return

        self._reload_mt5_accounts()
        selector.blockSignals(True)
        selector.clear()
        for account in self.mt5_accounts:
            marker = "● " if account.is_active else ""
            selector.addItem(f"{marker}{account.display_name}", account.account_key)

        selected_key = self.selected_mt5_account_key
        for index in range(selector.count()):
            if selector.itemData(index) == selected_key:
                selector.setCurrentIndex(index)
                break
        selector.blockSignals(False)

    def _on_mt5_selector_changed(self, index: int) -> None:
        selector = self._widget_ref("mt5_account_selector")
        if selector is None or index < 0:
            return

        account_key = str(selector.itemData(index) or "").strip()
        if not account_key or account_key == self.selected_mt5_account_key:
            return

        selected = self.mt5_account_service.set_active(account_key)
        if selected is None:
            return

        self._reload_mt5_accounts()
        self._apply_selected_mt5_account(selected, persist=True, refresh_runtime=True)
        self._refresh_mt5_account_selector()
        self._refresh_symbol_mapping_context()
        self._append_log(self._make_log("info", self._t("dashboard.mt5_accounts_switched", account=selected.display_name)))

    def _build_mt5_accounts_content(self) -> QWidget:
        content = QWidget()
        outer = QVBoxLayout(content)
        outer.setContentsMargins(16, 16, 16, 16)
        outer.setSpacing(16)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        viewport = QWidget()
        layout = QVBoxLayout(viewport)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(16)

        layout.addWidget(self._build_topbar())
        layout.addWidget(self._build_mt5_accounts_panel())
        layout.addStretch(1)

        scroll.setWidget(viewport)
        outer.addWidget(scroll)
        return content

    def _build_mt5_accounts_panel(self) -> QWidget:
        panel = QFrame()
        panel.setObjectName("Panel")
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(20, 20, 20, 20)
        layout.setSpacing(18)

        header = QHBoxLayout()
        heading = QVBoxLayout()
        title = QLabel(self._t("dashboard.mt5_accounts_title"))
        title.setStyleSheet("font-size: 20px; font-weight: 700; color: #f7fbff;")
        subtitle = QLabel(self._t("dashboard.mt5_accounts_subtitle"))
        subtitle.setObjectName("Caption")
        heading.addWidget(title)
        heading.addWidget(subtitle)
        add = QPushButton(self._t("common.add"))
        add.setObjectName("TopButton")
        add.clicked.connect(lambda: self._open_mt5_account_dialog())
        header.addLayout(heading, 1)
        header.addWidget(add)
        layout.addLayout(header)

        self.mt5_accounts_status_label = QLabel("")
        self.mt5_accounts_status_label.setObjectName("Caption")
        layout.addWidget(self.mt5_accounts_status_label)

        table = QTableWidget(0, 7)
        table.setHorizontalHeaderLabels([
            self._t("dashboard.mt5_accounts_column_name"),
            self._t("dashboard.mt5_accounts_column_path"),
            self._t("dashboard.mt5_accounts_column_lot"),
            self._t("dashboard.mt5_accounts_column_active"),
            self._t("dashboard.mt5_accounts_column_auto_trade"),
            self._t("dashboard.mt5_accounts_column_updated"),
            self._t("common.actions"),
        ])
        self.mt5_accounts_table = table
        self._fill_table(table, [], "mt5_accounts")
        table.setSelectionMode(QAbstractItemView.NoSelection)
        table.setSelectionBehavior(QAbstractItemView.SelectItems)
        self._configure_management_table(
            table,
            stretch_columns=(1,),
            fixed_widths={0: 140, 2: 72, 3: 76, 4: 96, 5: 160, 6: 278},
        )
        layout.addWidget(table)
        self._refresh_mt5_accounts_table()
        return panel

    def _build_mt5_accounts_panel_legacy(self) -> QWidget:
        panel = QFrame()
        panel.setObjectName("Panel")
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(20, 20, 20, 20)
        layout.setSpacing(18)

        title = QLabel(self._t("dashboard.mt5_accounts_title"))
        title.setStyleSheet("font-size: 20px; font-weight: 700; color: #f7fbff;")
        subtitle = QLabel(self._t("dashboard.mt5_accounts_subtitle"))
        subtitle.setObjectName("Caption")
        subtitle.setWordWrap(True)
        layout.addWidget(title)
        layout.addWidget(subtitle)

        form_card = QFrame()
        form_card.setObjectName("Card")
        form_layout = QVBoxLayout(form_card)
        form_layout.setContentsMargins(18, 18, 18, 18)
        form_layout.setSpacing(14)

        form_title = QLabel(self._t("dashboard.mt5_accounts_form_title"))
        form_title.setObjectName("Headline")
        form_layout.addWidget(form_title)

        name_col = QVBoxLayout()
        name_col.setSpacing(6)
        name_label = QLabel(self._t("dashboard.mt5_accounts_name"))
        name_label.setObjectName("Caption")
        name_input = QLineEdit()
        name_input.setPlaceholderText(self._t("dashboard.mt5_accounts_name_placeholder"))
        name_input.setStyleSheet(
            "QLineEdit { background: rgba(255,255,255,0.03); border: 1px solid rgba(255,255,255,0.08); "
            "border-radius: 12px; padding: 12px 14px; color: #f3f7ff; font-size: 13px; }"
        )
        self.mt5_accounts_name_input = name_input
        name_col.addWidget(name_label)
        name_col.addWidget(name_input)
        form_layout.addLayout(name_col)

        path_col = QVBoxLayout()
        path_col.setSpacing(6)
        path_label = QLabel(self._t("dashboard.mt5_accounts_path"))
        path_label.setObjectName("Caption")
        path_input = QLineEdit()
        path_input.setPlaceholderText("D:/MT5/terminal64.exe")
        path_input.setStyleSheet(
            "QLineEdit { background: rgba(255,255,255,0.03); border: 1px solid rgba(255,255,255,0.08); "
            "border-radius: 12px; padding: 12px 14px; color: #f3f7ff; font-size: 13px; }"
        )
        self.mt5_accounts_path_input = path_input
        path_col.addWidget(path_label)
        path_col.addWidget(path_input)
        form_layout.addLayout(path_col)

        lot_col = QVBoxLayout()
        lot_col.setSpacing(6)
        lot_label = QLabel(self._t("dashboard.mt5_accounts_default_lot"))
        lot_label.setObjectName("Caption")
        lot_input = QLineEdit(f"{self.settings.mt5_default_lot:g}")
        lot_input.setPlaceholderText("0.01")
        lot_input.setStyleSheet(
            "QLineEdit { background: rgba(255,255,255,0.03); border: 1px solid rgba(255,255,255,0.08); "
            "border-radius: 12px; padding: 12px 14px; color: #f3f7ff; font-size: 13px; }"
        )
        self.mt5_accounts_lot_input = lot_input
        lot_col.addWidget(lot_label)
        lot_col.addWidget(lot_input)
        form_layout.addLayout(lot_col)

        action_row = QHBoxLayout()
        action_row.setSpacing(12)
        browse_button = QPushButton(self._t("dashboard.mt5_accounts_browse"))
        browse_button.setObjectName("TopButton")
        browse_button.clicked.connect(self._browse_mt5_account_path)
        action_row.addWidget(browse_button)

        save_button = QPushButton(self._t("dashboard.mt5_accounts_save"))
        save_button.setObjectName("TopButton")
        save_button.clicked.connect(self._save_mt5_account)
        action_row.addWidget(save_button)

        set_active_button = QPushButton(self._t("dashboard.mt5_accounts_set_active"))
        set_active_button.setObjectName("TopButton")
        set_active_button.clicked.connect(self._set_selected_mt5_account_active)
        action_row.addWidget(set_active_button)

        open_button = QPushButton(self._t("dashboard.mt5_accounts_open"))
        open_button.setObjectName("TopButton")
        open_button.clicked.connect(self._launch_selected_mt5_from_dashboard)
        action_row.addWidget(open_button)

        delete_button = QPushButton(self._t("dashboard.mt5_accounts_delete"))
        delete_button.setObjectName("TopButton")
        delete_button.clicked.connect(self._delete_selected_mt5_account)
        action_row.addWidget(delete_button)
        action_row.addStretch(1)
        form_layout.addLayout(action_row)

        self.mt5_accounts_status_label = QLabel(self._t("dashboard.mt5_accounts_ready"))
        self.mt5_accounts_status_label.setObjectName("Caption")
        self.mt5_accounts_status_label.setWordWrap(True)
        form_layout.addWidget(self.mt5_accounts_status_label)
        layout.addWidget(form_card)

        table_card = QFrame()
        table_card.setObjectName("Card")
        table_layout = QVBoxLayout(table_card)
        table_layout.setContentsMargins(18, 18, 18, 18)
        table_layout.setSpacing(12)
        table_title = QLabel(self._t("dashboard.mt5_accounts_table_title"))
        table_title.setObjectName("Headline")
        table_layout.addWidget(table_title)

        table = QTableWidget(0, 6)
        table.setHorizontalHeaderLabels(
            [
                self._t("dashboard.mt5_accounts_column_name"),
                self._t("dashboard.mt5_accounts_column_path"),
                self._t("dashboard.mt5_accounts_column_lot"),
                self._t("dashboard.mt5_accounts_column_active"),
                self._t("dashboard.mt5_accounts_column_auto_trade"),
                self._t("dashboard.mt5_accounts_column_updated"),
            ]
        )
        table.setSelectionMode(QAbstractItemView.SingleSelection)
        table.setSelectionBehavior(QAbstractItemView.SelectRows)
        table.cellClicked.connect(self._on_mt5_account_row_selected)
        self.mt5_accounts_table = table
        self._fill_table(table, [], "mt5_accounts")
        table_layout.addWidget(table)
        layout.addWidget(table_card)

        self._refresh_mt5_accounts_table()
        self._fill_mt5_account_form_from_selected()
        return panel

    def _refresh_mt5_accounts_table(self) -> None:
        table = self._widget_ref("mt5_accounts_table")
        if table is None:
            return

        self._reload_mt5_accounts()
        table.clearContents()
        table.setRowCount(len(self.mt5_accounts))
        for row_index, account in enumerate(self.mt5_accounts):
            name_item = QTableWidgetItem(account.display_name)
            name_item.setData(Qt.UserRole, account.account_key)
            path_item = QTableWidgetItem(account.terminal_path)
            path_item.setToolTip(account.terminal_path)
            lot_item = QTableWidgetItem(f"{account.default_lot:g}")
            active_item = QTableWidgetItem(self._t("dashboard.mt5_accounts_active_yes") if account.is_active else self._t("dashboard.mt5_accounts_active_no"))
            updated_item = QTableWidgetItem(self._compact_timestamp(account.updated_at))
            lot_item.setTextAlignment(Qt.AlignCenter)
            active_item.setTextAlignment(Qt.AlignCenter)
            updated_item.setTextAlignment(Qt.AlignCenter)
            auto_trade_toggle = QPushButton()
            auto_trade_toggle.setCheckable(True)
            auto_trade_toggle.setChecked(account.auto_trade_enabled)
            auto_trade_toggle.setCursor(Qt.PointingHandCursor)
            auto_trade_toggle.setFixedSize(58, 30)
            self._style_mt5_auto_trade_toggle(auto_trade_toggle, account.auto_trade_enabled)
            auto_trade_toggle.toggled.connect(
                lambda checked, account_key=account.account_key, button=auto_trade_toggle: self._toggle_mt5_account_auto_trade(
                    account_key,
                    checked,
                    button,
                )
            )
            table.setItem(row_index, 0, name_item)
            table.setItem(row_index, 1, path_item)
            table.setItem(row_index, 2, lot_item)
            table.setItem(row_index, 3, active_item)
            table.setCellWidget(row_index, 4, self._centered_cell_widget(auto_trade_toggle))
            table.setItem(row_index, 5, updated_item)
            table.setCellWidget(
                row_index,
                6,
                self._mt5_account_action_widget(account),
            )

        self._fit_management_table_height(table, len(self.mt5_accounts))

    def _open_mt5_account_dialog(self, account: MT5AccountConfig | None = None) -> None:
        dialog, layout = self._management_dialog(
            self._t("dashboard.mt5_accounts_edit_title") if account else self._t("dashboard.mt5_accounts_add_title"),
            width=620,
        )
        name_input = self._dialog_field(
            layout,
            self._t("dashboard.mt5_accounts_name"),
            account.display_name if account else "",
            self._t("dashboard.mt5_accounts_name_placeholder"),
        )
        path_input = self._dialog_field(
            layout,
            self._t("dashboard.mt5_accounts_path"),
            account.terminal_path if account else "",
            "D:/MT5/terminal64.exe",
        )
        browse = QPushButton(self._t("dashboard.mt5_accounts_browse"))

        def browse_path() -> None:
            selected_path, _ = QFileDialog.getOpenFileName(
                dialog,
                self._t("mt5.file_dialog_title"),
                str(Path(path_input.text()).parent) if path_input.text().strip() else "",
                "MT5 Terminal (terminal.exe terminal64.exe);;Executable (*.exe);;All Files (*.*)",
            )
            if selected_path:
                path_input.setText(selected_path)

        browse.clicked.connect(browse_path)
        layout.addWidget(browse, 0, Qt.AlignLeft)
        lot_input = self._dialog_field(
            layout,
            self._t("dashboard.mt5_accounts_default_lot"),
            f"{account.default_lot:g}" if account else f"{self.settings.mt5_default_lot:g}",
            "0.01",
        )

        error = QLabel("")
        error.setStyleSheet("color: #ff8b8b;")
        layout.addWidget(error)
        save = self._dialog_actions(layout, dialog, self._t("common.save"))

        def persist() -> None:
            try:
                default_lot = self._parse_lot_input(lot_input.text())
                validated_path = self.mt5_launcher.validate_terminal_path(path_input.text().strip())
            except (ValueError, MT5LauncherError) as exc:
                error.setText(str(exc))
                return
            existing_path_account = self.mt5_account_service.get_account_by_path(str(validated_path))
            if existing_path_account is not None and (
                account is None or existing_path_account.account_key != account.account_key
            ):
                error.setText(
                    self._t(
                        "dashboard.mt5_accounts_path_exists",
                        account=existing_path_account.display_name,
                    )
                )
                return
            saved = self.mt5_account_service.upsert_account(
                display_name=name_input.text().strip(),
                terminal_path=str(validated_path),
                default_lot=default_lot,
                account_key=account.account_key if account else None,
                set_active=not self.mt5_account_service.list_accounts(),
            )
            self._reload_mt5_accounts()
            if saved.is_active:
                self._apply_selected_mt5_account(saved, persist=True, refresh_runtime=True)
            dialog.accept()
            self._refresh_mt5_accounts_table()
            self._refresh_mt5_account_selector()
            self._refresh_symbol_mapping_context()
            status = self._widget_ref("mt5_accounts_status_label")
            if status is not None:
                status.setText(self._t("dashboard.mt5_accounts_saved", account=saved.display_name))

        save.clicked.connect(persist)
        dialog.exec()

    def _delete_mt5_account(self, account: MT5AccountConfig) -> None:
        if not self._confirm_delete(account.display_name):
            return
        deleted = self.mt5_account_service.delete_account(account.account_key)
        if deleted is None:
            return
        self._reload_mt5_accounts()
        fallback = self.mt5_account_service.get_active_account()
        if fallback is not None:
            self._apply_selected_mt5_account(fallback, persist=True, refresh_runtime=True)
        else:
            self.selected_mt5_account_key = ""
            self.context["selected_mt5_account_key"] = ""
            self.context["mt5_terminal_path"] = self.user_mt5_terminal_path
            self._save_app_state(selected_mt5_account_key="")
            self.account_snapshot = None
            self.current_positions = []
            self._refresh_metrics_panel()
            self._refresh_positions_table()
        self._refresh_mt5_accounts_table()
        self._refresh_mt5_account_selector()
        self._refresh_symbol_mapping_context()
        status = self._widget_ref("mt5_accounts_status_label")
        if status is not None:
            status.setText(self._t("dashboard.mt5_accounts_deleted", account=deleted.display_name))

    def _set_mt5_account_active(self, account: MT5AccountConfig) -> None:
        selected = self.mt5_account_service.set_active(account.account_key)
        if selected is None:
            return
        self._reload_mt5_accounts()
        self._apply_selected_mt5_account(selected, persist=True, refresh_runtime=True)
        self._refresh_mt5_accounts_table()
        self._refresh_mt5_account_selector()
        self._refresh_symbol_mapping_context()
        status = self._widget_ref("mt5_accounts_status_label")
        if status is not None:
            status.setText(self._t("dashboard.mt5_accounts_set_active_done", account=selected.display_name))

    def _launch_mt5_account(self, account: MT5AccountConfig) -> None:
        status = self._widget_ref("mt5_accounts_status_label")
        try:
            self.mt5_launcher.launch_minimized(account.terminal_path)
        except MT5LauncherError as exc:
            if status is not None:
                status.setText(str(exc))
            return
        if status is not None:
            status.setText(self._t("dashboard.mt5_accounts_opened", account=account.display_name))

    def _style_mt5_auto_trade_toggle(self, button: QPushButton, enabled: bool) -> None:
        button.setText("●")
        button.setToolTip(
            self._t("dashboard.mt5_accounts_auto_trade_on")
            if enabled
            else self._t("dashboard.mt5_accounts_auto_trade_off")
        )
        if enabled:
            button.setStyleSheet(
                "QPushButton { background: #2fcf68; border: 1px solid rgba(73,223,104,0.75); "
                "border-radius: 15px; padding: 0 8px; color: #ffffff; font-size: 18px; "
                "font-weight: 900; text-align: right; }"
                "QPushButton:hover { background: #38dd74; }"
            )
        else:
            button.setStyleSheet(
                "QPushButton { background: rgba(142,160,187,0.28); border: 1px solid rgba(255,255,255,0.14); "
                "border-radius: 15px; padding: 0 8px; color: #d7e0ef; font-size: 18px; "
                "font-weight: 900; text-align: left; }"
                "QPushButton:hover { background: rgba(142,160,187,0.38); }"
            )

    def _toggle_mt5_account_auto_trade(
        self,
        account_key: str,
        enabled: bool,
        button: QPushButton,
    ) -> None:
        if not self._is_admin():
            button.blockSignals(True)
            button.setChecked(False)
            button.blockSignals(False)
            self._style_mt5_auto_trade_toggle(button, False)
            return

        account = self.mt5_account_service.set_auto_trade_enabled(account_key, enabled)
        if account is None:
            return
        self._style_mt5_auto_trade_toggle(button, account.auto_trade_enabled)
        self._reload_mt5_accounts()

        status_label = self._widget_ref("mt5_accounts_status_label")
        status_key = (
            "dashboard.mt5_accounts_auto_trade_enabled"
            if account.auto_trade_enabled
            else "dashboard.mt5_accounts_auto_trade_disabled"
        )
        message = self._t(status_key, account=account.display_name)
        if status_label is not None:
            status_label.setText(message)
        self._append_log(self._make_log("success" if account.auto_trade_enabled else "warning", message))

    def _current_mt5_account_row_key(self) -> str:
        table = self._widget_ref("mt5_accounts_table")
        if table is None:
            return ""
        row = table.currentRow()
        if row < 0:
            return ""
        item = table.item(row, 0)
        return str(item.data(Qt.UserRole) if item is not None else "").strip()

    def _on_mt5_account_row_selected(self, row: int, _column: int) -> None:
        table = self._widget_ref("mt5_accounts_table")
        if table is None or row < 0:
            return
        item = table.item(row, 0)
        if item is None:
            return
        account_key = str(item.data(Qt.UserRole) or "").strip()
        if not account_key:
            return
        account = self.mt5_account_service.get_account(account_key)
        if account is None:
            return
        name_input = self._widget_ref("mt5_accounts_name_input")
        path_input = self._widget_ref("mt5_accounts_path_input")
        lot_input = self._widget_ref("mt5_accounts_lot_input")
        if name_input is not None:
            name_input.setText(account.display_name)
        if path_input is not None:
            path_input.setText(account.terminal_path)
        if lot_input is not None:
            lot_input.setText(f"{account.default_lot:g}")

    def _fill_mt5_account_form_from_selected(self) -> None:
        selected = self._selected_mt5_account()
        if selected is None:
            return
        name_input = self._widget_ref("mt5_accounts_name_input")
        path_input = self._widget_ref("mt5_accounts_path_input")
        lot_input = self._widget_ref("mt5_accounts_lot_input")
        if name_input is not None and not name_input.text().strip():
            name_input.setText(selected.display_name)
        if path_input is not None and not path_input.text().strip():
            path_input.setText(selected.terminal_path)
        if lot_input is not None and not lot_input.text().strip():
            lot_input.setText(f"{selected.default_lot:g}")

    def _browse_mt5_account_path(self) -> None:
        selected_path, _ = QFileDialog.getOpenFileName(
            self,
            self._t("mt5.file_dialog_title"),
            "",
            "MT5 Terminal (terminal.exe terminal64.exe);;Executable (*.exe);;All Files (*.*)",
        )
        if not selected_path:
            return
        path_input = self._widget_ref("mt5_accounts_path_input")
        if path_input is not None:
            path_input.setText(selected_path)

    def _save_mt5_account(self) -> None:
        name_input = self._widget_ref("mt5_accounts_name_input")
        path_input = self._widget_ref("mt5_accounts_path_input")
        lot_input = self._widget_ref("mt5_accounts_lot_input")
        status_label = self._widget_ref("mt5_accounts_status_label")
        display_name = name_input.text().strip() if name_input is not None else ""
        terminal_path = path_input.text().strip() if path_input is not None else ""
        try:
            default_lot = self._parse_lot_input(lot_input.text() if lot_input is not None else "")
        except ValueError as exc:
            if status_label is not None:
                status_label.setText(str(exc))
            return

        try:
            validated_path = self.mt5_launcher.validate_terminal_path(terminal_path)
        except MT5LauncherError as exc:
            if status_label is not None:
                status_label.setText(str(exc))
            return

        account_key = self._resolve_mt5_account_key_for_save(str(validated_path))
        should_set_active = not self.mt5_accounts or not self._selected_mt5_account()
        saved = self.mt5_account_service.upsert_account(
            display_name=display_name,
            terminal_path=str(validated_path),
            default_lot=default_lot,
            account_key=account_key or None,
            set_active=should_set_active,
        )
        self._reload_mt5_accounts()
        if saved.is_active:
            self._apply_selected_mt5_account(saved, persist=True, refresh_runtime=True)
        self._refresh_mt5_accounts_table()
        self._refresh_mt5_account_selector()
        self._refresh_symbol_mapping_context()
        if status_label is not None:
            status_label.setText(self._t("dashboard.mt5_accounts_saved", account=saved.display_name))

    def _resolve_mt5_account_key_for_save(self, validated_terminal_path: str) -> str:
        selected_key = self._current_mt5_account_row_key()
        if not selected_key:
            existing = self.mt5_account_service.get_account_by_path(validated_terminal_path)
            return existing.account_key if existing is not None else ""

        selected_account = self.mt5_account_service.get_account(selected_key)
        if selected_account is None:
            existing = self.mt5_account_service.get_account_by_path(validated_terminal_path)
            return existing.account_key if existing is not None else ""

        if self._normalize_path_text(selected_account.terminal_path) == self._normalize_path_text(validated_terminal_path):
            return selected_account.account_key

        existing = self.mt5_account_service.get_account_by_path(validated_terminal_path)
        return existing.account_key if existing is not None else ""

    @staticmethod
    def _normalize_path_text(path_value: str) -> str:
        return str(Path(path_value).expanduser()).strip().lower()

    def _set_selected_mt5_account_active(self) -> None:
        status_label = self._widget_ref("mt5_accounts_status_label")
        account_key = self._current_mt5_account_row_key()
        if not account_key:
            if status_label is not None:
                status_label.setText(self._t("dashboard.mt5_accounts_select_required"))
            return
        selected = self.mt5_account_service.set_active(account_key)
        if selected is None:
            return
        self._reload_mt5_accounts()
        self._apply_selected_mt5_account(selected, persist=True, refresh_runtime=True)
        self._refresh_mt5_accounts_table()
        self._refresh_mt5_account_selector()
        self._refresh_symbol_mapping_context()
        if status_label is not None:
            status_label.setText(self._t("dashboard.mt5_accounts_set_active_done", account=selected.display_name))

    def _delete_selected_mt5_account(self) -> None:
        status_label = self._widget_ref("mt5_accounts_status_label")
        account_key = self._current_mt5_account_row_key()
        if not account_key:
            if status_label is not None:
                status_label.setText(self._t("dashboard.mt5_accounts_select_required"))
            return
        deleted = self.mt5_account_service.delete_account(account_key)
        if deleted is None:
            return

        self._reload_mt5_accounts()
        fallback = self.mt5_account_service.get_active_account()
        if fallback is not None:
            self._apply_selected_mt5_account(fallback, persist=True, refresh_runtime=True)
        else:
            self.selected_mt5_account_key = ""
            self.context["selected_mt5_account_key"] = ""
            self.context["mt5_terminal_path"] = self.user_mt5_terminal_path
            self._save_app_state(selected_mt5_account_key="")
            self.account_snapshot = None
            self.current_positions = []
            self._refresh_metrics_panel()
            self._refresh_positions_table()
        self._refresh_mt5_accounts_table()
        self._refresh_mt5_account_selector()
        self._refresh_symbol_mapping_context()
        if status_label is not None:
            status_label.setText(self._t("dashboard.mt5_accounts_deleted", account=deleted.display_name))

    def _launch_selected_mt5_from_dashboard(self) -> None:
        status_label = self._widget_ref("mt5_accounts_status_label")
        account_key = self._current_mt5_account_row_key() or self.selected_mt5_account_key
        if not account_key:
            if status_label is not None:
                status_label.setText(self._t("dashboard.mt5_accounts_select_required"))
            return

        account = self.mt5_account_service.get_account(account_key)
        if account is None:
            return

        try:
            self.mt5_launcher.launch_minimized(account.terminal_path)
        except MT5LauncherError as exc:
            if status_label is not None:
                status_label.setText(str(exc))
            return

        if status_label is not None:
            status_label.setText(self._t("dashboard.mt5_accounts_opened", account=account.display_name))

    def _top_chip(self, icon_name: str, text: str, icon_bg: str, suffix: str | None = None, command=None) -> QWidget:
        chip = QPushButton(text if suffix is None else f"{text}   {suffix}")
        chip.setObjectName("TopButton")
        chip.setCursor(Qt.PointingHandCursor)
        chip.setIcon(fluent_icon(icon_name, color="#ffffff"))
        chip.setIconSize(QSize(18, 18))
        if command is not None:
            chip.clicked.connect(command)
        chip.setStyleSheet(
            chip.styleSheet()
            + f"QPushButton#TopButton {{ background: rgba(255,255,255,0.04); }}"
        )
        return chip

    def _build_status_cards(self) -> QGridLayout:
        grid = QGridLayout()
        grid.setHorizontalSpacing(16)
        grid.setVerticalSpacing(16)
        for column in range(4):
            grid.setColumnStretch(column, 1)
        grid.addWidget(
            self._status_card(
                "Telegram",
                "send",
                "@{}".format(self.context.get("telegram_username") or "tayduky_trading"),
                self._t("dashboard.telegram_connected"),
                "#39d353",
                "#229ED9",
            ),
            0,
            0,
        )
        mt5_card = self._status_card(
            "MT5",
            "chart",
            self._mt5_card_detail_text(),
            self._t("dashboard.mt5_connected"),
            "#39d353",
            "#3fb950",
        )
        grid.addWidget(mt5_card, 0, 1)
        grid.addWidget(
            self._build_license_card(),
            0,
            2,
        )
        grid.addWidget(
            self._status_card(
                self._t("dashboard.top_auto"),
                "robot",
                self._auto_trading_detail_text(),
                self._auto_trading_status_text(),
                self._auto_trading_status_color(),
                "#7c4dff",
                bind_auto_trading_labels=True,
            ),
            0,
            3,
        )
        return grid

    def _build_license_card(self) -> QWidget:
        card = QFrame()
        card.setObjectName("Card")
        self.license_card = card
        card.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        card.setMinimumHeight(140)

        layout = QHBoxLayout(card)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(14)

        self.license_icon_box = QLabel()
        self.license_icon_box.setFixedSize(52, 52)
        self.license_icon_box.setAlignment(Qt.AlignCenter)
        layout.addWidget(self.license_icon_box)

        text_col = QVBoxLayout()
        text_col.setSpacing(4)

        title_row = QHBoxLayout()
        title_row.setSpacing(8)
        header = QLabel(self._t("license.title"))
        header.setObjectName("Headline")
        self.license_badge_label = QLabel()
        self.license_badge_label.setStyleSheet(
            "padding: 3px 8px; font-size: 10px; font-weight: 700;"
        )
        title_row.addWidget(header)
        title_row.addWidget(self.license_badge_label, 0, Qt.AlignVCenter)
        title_row.addStretch(1)

        self.license_primary_label = QLabel()
        self.license_primary_label.setStyleSheet("font-size: 16px; font-weight: 700; color: #f7fbff;")

        self.license_status_label = QLabel()
        self.license_status_label.setStyleSheet("font-size: 12px; font-weight: 700;")

        self.license_detail_label = QLabel()
        self.license_detail_label.setObjectName("Caption")

        self.license_note_label = QLabel()
        self.license_note_label.setStyleSheet("font-size: 11px; color: #b7c7de;")
        self.license_note_label.setWordWrap(True)
        self.license_note_label.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)

        text_col.addLayout(title_row)
        text_col.addWidget(self.license_primary_label)
        text_col.addWidget(self.license_status_label)
        text_col.addWidget(self.license_detail_label)
        text_col.addWidget(self.license_note_label)
        layout.addLayout(text_col, 1)

        self._update_license_card()
        return card

    def _license_card_state(self, license_info: LicenseInfo) -> dict[str, str]:
        status = (license_info.status or "").strip().lower()

        if license_info.is_valid:
            if license_info.days_remaining is None:
                status_text = self._t("license.active_status")
                badge_text = self._t("license.badge_active")
                return {
                    "primary": self._t("license.active_primary"),
                    "status_text": status_text,
                    "status_color": "#39d353",
                    "detail": self._t("license.expiry_detail", date=license_info.expires_at or self._t("license.no_expiry")),
                    "note": license_info.note or license_info.message or self._t("license.valid_note"),
                    "badge_text": badge_text,
                    "badge_color": "rgba(57,211,83,0.18)",
                    "badge_text_color": "#39d353",
                    "accent_color": "#39d353",
                }

            if license_info.days_remaining <= 0:
                primary = self._t("license.expiring_today")
                status_text = self._t("license.renew_today")
                badge_text = self._t("license.badge_today")
                return {
                    "primary": primary,
                    "status_text": status_text,
                    "status_color": "#ffbe55",
                    "detail": self._t("license.expiry_detail", date=license_info.expires_at or self._t("license.no_expiry")),
                    "note": license_info.note or license_info.message or self._t("license.expiring_note"),
                    "badge_text": badge_text,
                    "badge_color": "rgba(255,190,85,0.18)",
                    "badge_text_color": "#ffbe55",
                    "accent_color": "#ffbe2e",
                }
            else:
                primary = self._t("license.remaining_days", days=license_info.days_remaining)
                status_text = self._t("license.status_running")
                badge_text = self._t("license.badge_active")

            return {
                "primary": primary,
                "status_text": status_text,
                "status_color": "#39d353",
                "detail": self._t("license.expiry_detail", date=license_info.expires_at or self._t("license.no_expiry")),
                "note": license_info.note or license_info.message or self._t("license.valid_note"),
                "badge_text": badge_text,
                "badge_color": "rgba(57,211,83,0.18)",
                "badge_text_color": "#39d353",
                "accent_color": "#39d353",
            }

        if status == "blocked":
            primary = self._t("license.blocked_primary")
            badge_text = self._t("license.badge_blocked")
            status_text = self._t("license.blocked_status")
            accent_color = "#ff5d5d"
            status_color = "#ff5d5d"
            badge_color = "rgba(255,93,93,0.18)"
            badge_text_color = "#ff7d7d"
        elif status == "expired":
            primary = self._t("license.expired_primary")
            badge_text = self._t("license.badge_expired")
            status_text = self._t("license.expired_status")
            accent_color = "#ff5d5d"
            status_color = "#ff5d5d"
            badge_color = "rgba(255,93,93,0.18)"
            badge_text_color = "#ff7d7d"
        elif status == "pending":
            primary = self._t("license.pending_primary")
            badge_text = self._t("license.badge_pending")
            status_text = self._t("license.pending_status")
            accent_color = "#ffbe2e"
            status_color = "#ffbe55"
            badge_color = "rgba(255,190,85,0.18)"
            badge_text_color = "#ffbe55"
        elif status == "missing":
            primary = self._t("license.missing_primary")
            badge_text = self._t("license.badge_missing")
            status_text = self._t("license.missing_status")
            accent_color = "#ffbe2e"
            status_color = "#ffbe55"
            badge_color = "rgba(255,190,85,0.18)"
            badge_text_color = "#ffbe55"
        else:
            primary = status.upper() if status else self._t("license.check_primary")
            badge_text = self._t("license.badge_check")
            status_text = self._t("license.check_status")
            accent_color = "#ffbe2e"
            status_color = "#ffbe55"
            badge_color = "rgba(255,190,85,0.18)"
            badge_text_color = "#ffbe55"

        return {
            "primary": primary,
            "status_text": status_text,
            "status_color": status_color,
            "detail": self._t("license.expiry_detail", date=license_info.expires_at or self._t("license.no_expiry")),
            "note": license_info.note or license_info.message or self._t("license.no_note"),
            "badge_text": badge_text,
            "badge_color": badge_color,
            "badge_text_color": badge_text_color,
            "accent_color": accent_color,
        }

    def _status_card(
        self,
        title: str,
        icon_name: str,
        subtitle: str,
        status_text: str,
        status_color: str,
        accent_color: str,
        bind_license_labels: bool = False,
        bind_auto_trading_labels: bool = False,
    ) -> QWidget:
        card = QFrame()
        card.setObjectName("Card")
        card.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        card.setMinimumHeight(140)
        layout = QHBoxLayout(card)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(14)

        icon_box = QLabel()
        icon_box.setFixedSize(52, 52)
        icon_box.setAlignment(Qt.AlignCenter)
        icon_box.setStyleSheet(
            f"background: qlineargradient(x1:0,y1:0,x2:1,y2:1,stop:0 {accent_color}, stop:1 rgba(255,255,255,0.08));"
            "border-radius: 16px;"
        )
        icon_box.setPixmap(fluent_pixmap(icon_name, color="#ffffff", size=26))
        layout.addWidget(icon_box)

        text_col = QVBoxLayout()
        header = QLabel(title)
        header.setObjectName("Headline")
        status = QLabel(f"\u25cf {status_text}")
        status.setStyleSheet(f"color: {status_color}; font-size: 12px; font-weight: 700;")
        detail = QLabel(subtitle)
        detail.setObjectName("Caption")
        detail.setWordWrap(True)
        detail.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        text_col.addWidget(header)
        text_col.addWidget(status)
        text_col.addWidget(detail)
        layout.addLayout(text_col)

        if bind_license_labels:
            self.license_status_label = status
            self.license_detail_label = detail
        elif bind_auto_trading_labels:
            self.auto_trading_card_status_label = status
            self.auto_trading_card_detail_label = detail
        elif title == "MT5":
            self.mt5_card_status_label = status
            self.mt5_card_detail_label = detail

        return card

    def _build_system_metrics_panel(self) -> QWidget:
        panel = QFrame()
        panel.setObjectName("Panel")
        layout = QHBoxLayout(panel)
        layout.setContentsMargins(18, 16, 18, 16)
        layout.setSpacing(32)

        metrics_data = [
            ("ping", self._t("dashboard.metric_ping"), "ms", "#3b82f6"),
            ("cpu", self._t("dashboard.metric_cpu"), "%", "#f59e0b"),
            ("ram", self._t("dashboard.metric_ram"), "%", "#ef4444"),
            ("logs", self._t("dashboard.metric_logs"), "KB", "#8b5cf6"),
            ("db", self._t("dashboard.metric_db"), "KB", "#10b981"),
        ]

        for metric_key, label_text, unit, color in metrics_data:
            metric_box = QVBoxLayout()
            metric_box.setSpacing(4)
            
            label = QLabel(label_text)
            label.setStyleSheet("font-size: 12px; color: #b4c3d9; font-weight: 500;")
            
            value = QLabel("--")
            value.setStyleSheet(f"font-size: 20px; font-weight: 700; color: {color};")
            self.system_metrics_labels[metric_key] = value
            
            unit_label = QLabel(unit)
            unit_label.setStyleSheet("font-size: 11px; color: #7d8fa8;")
            
            metric_box.addWidget(label)
            metric_box.addWidget(value)
            metric_box.addWidget(unit_label)
            
            layout.addLayout(metric_box)
        
        layout.addStretch(1)
        self._refresh_system_metrics()
        return panel

    def _refresh_system_metrics(self) -> None:
        try:
            self.system_metrics = self.metrics_service.collect()
            effective_ping_ms = self.mt5_ping_ms if self.mt5_ping_ms is not None else self.system_metrics.ping_ms
            ping_text = str(effective_ping_ms) if effective_ping_ms is not None else "--"
            cpu_text = f"{self.system_metrics.cpu_percent:.1f}" if self.system_metrics.cpu_percent is not None else "--"
            ram_text = f"{self.system_metrics.ram_percent:.1f}" if self.system_metrics.ram_percent is not None else "--"
            logs_text = "--"
            db_text = "--"
            
            ping_label = self.system_metrics_labels.get("ping")
            if ping_label and isValid(ping_label):
                ping_label.setText(ping_text)
            
            cpu_label = self.system_metrics_labels.get("cpu")
            if cpu_label and isValid(cpu_label):
                cpu_label.setText(cpu_text)
            
            ram_label = self.system_metrics_labels.get("ram")
            if ram_label and isValid(ram_label):
                ram_label.setText(ram_text)
            
            logs_label = self.system_metrics_labels.get("logs")
            logs_kb = self.system_metrics.logs_size_bytes / 1024
            logs_text = f"{logs_kb:.1f}KB"
            if logs_label and isValid(logs_label):
                logs_label.setText(f"{logs_kb:.1f}")
            
            db_label = self.system_metrics_labels.get("db")
            db_kb = self.system_metrics.db_size_bytes / 1024
            db_text = f"{db_kb:.1f}KB"
            if db_label and isValid(db_label):
                db_label.setText(f"{db_kb:.1f}")

            footer_ping = self.footer_metrics_labels.get("ping")
            if footer_ping is not None and isValid(footer_ping):
                footer_ping.setText(f"{ping_text}ms" if ping_text != "--" else "--")

            footer_cpu = self.footer_metrics_labels.get("cpu")
            if footer_cpu is not None and isValid(footer_cpu):
                footer_cpu.setText(f"{cpu_text}%" if cpu_text != "--" else "--")

            footer_ram = self.footer_metrics_labels.get("ram")
            if footer_ram is not None and isValid(footer_ram):
                footer_ram.setText(f"{ram_text}%" if ram_text != "--" else "--")

            footer_logs = self.footer_metrics_labels.get("logs")
            if footer_logs is not None and isValid(footer_logs):
                footer_logs.setText(logs_text)

            footer_db = self.footer_metrics_labels.get("db")
            if footer_db is not None and isValid(footer_db):
                footer_db.setText(db_text)
        except Exception:
            pass  # Không để lỗi metrics làm crash UI

    def _build_metrics_panel(self) -> QWidget:
        panel = QFrame()
        panel.setObjectName("Panel")
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(18, 18, 18, 18)
        layout.setSpacing(14)

        header = QHBoxLayout()
        title_col = QVBoxLayout()
        title_col.setSpacing(4)
        title = QLabel(self._t("dashboard.account_title"))
        title.setStyleSheet("font-size: 16px; font-weight: 700; color: #f7fbff;")
        self.account_context_label = QLabel("--")
        self.account_context_label.setObjectName("Caption")
        self.account_context_label.setWordWrap(True)
        title_col.addWidget(title)
        title_col.addWidget(self.account_context_label)
        header.addLayout(title_col)
        header.addStretch(1)
        layout.addLayout(header)

        metrics = QGridLayout()
        metrics.setHorizontalSpacing(22)
        metrics.setVerticalSpacing(8)
        values = [
            ("balance", self._t("dashboard.metric_balance"), "--", "USD", None),
            ("equity", self._t("dashboard.metric_equity"), "--", "USD", None),
            ("profit", self._t("dashboard.metric_float_profit"), "--", "USD", "#49df68"),
            ("margin", self._t("dashboard.metric_margin"), "--", "USD", None),
            ("free_margin", self._t("dashboard.metric_free_margin"), "--", "USD", None),
            ("margin_level", self._t("dashboard.metric_margin_level"), "--", "", "#4da7ff"),
            ("leverage", self._t("dashboard.metric_leverage"), "--", "", None),
        ]
        self.metric_value_labels = {}
        for index, (metric_key, label, value, unit, color) in enumerate(values):
            card = QFrame()
            card.setStyleSheet("background: transparent;")
            col = QVBoxLayout(card)
            col.setContentsMargins(0, 0, 0, 0)
            col.setSpacing(4)
            lbl = QLabel(label)
            lbl.setObjectName("MetricSub")
            val = QLabel(value)
            val.setObjectName("MetricValue")
            if color:
                val.setStyleSheet(f"font-size: 18px; font-weight: 700; color: {color};")
            self.metric_value_labels[metric_key] = val
            sub = QLabel(unit)
            sub.setObjectName("MetricSub")
            col.addWidget(lbl)
            col.addWidget(val)
            col.addWidget(sub)
            metrics.addWidget(card, 0, index)
        layout.addLayout(metrics)
        self._refresh_metrics_panel()
        return panel

    def _mt5_card_detail_text(self) -> str:
        selected_account = self._selected_mt5_account()
        if self.account_snapshot is not None:
            return f"{self.account_snapshot.server}  |  #{self.account_snapshot.login}"
        if selected_account is not None:
            return selected_account.display_name
        return Path(self._selected_mt5_terminal_path()).stem or "terminal64"

    def _build_signals_panel(self) -> QWidget:
        panel = QFrame()
        panel.setObjectName("Panel")
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(self._panel_header(self._t("dashboard.latest_signals"), show_more=False))

        table = QTableWidget(0, 8)
        table.setHorizontalHeaderLabels([
            self._t("dashboard.table_signal_time"),
            self._t("dashboard.table_signal_source"),
            self._t("dashboard.table_signal_symbol"),
            self._t("dashboard.table_signal_type"),
            self._t("dashboard.table_signal_price"),
            self._t("dashboard.table_signal_sl"),
            self._t("dashboard.table_signal_tp"),
            self._t("dashboard.table_signal_status"),
        ])
        self.signals_table = table
        self._fill_table(table, [], "signal")
        self._refresh_signals_table()
        layout.addWidget(table)
        return panel

    def _build_positions_panel(self) -> QWidget:
        panel = QFrame()
        panel.setObjectName("Panel")
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(self._panel_header(self._t("dashboard.open_positions"), show_more=False))

        table = QTableWidget(0, 7)
        table.setHorizontalHeaderLabels([
            self._t("dashboard.table_pos_ticket"),
            self._t("dashboard.table_pos_symbol"),
            self._t("dashboard.table_pos_type"),
            self._t("dashboard.table_pos_lot"),
            self._t("dashboard.table_pos_entry"),
            self._t("dashboard.table_pos_current"),
            self._t("dashboard.table_pos_profit"),
        ])
        self.positions_table = table
        self._fill_table(table, [], "position")
        layout.addWidget(table)

        total = QLabel(self._t("dashboard.total_profit"))
        total.setStyleSheet("padding: 14px 16px 18px 16px; color: #49df68; font-size: 16px; font-weight: 700;")
        self.total_profit_label = total
        self._refresh_positions_table()
        layout.addWidget(total)
        return panel

    def _panel_header(self, title_text: str, show_more: bool = True) -> QWidget:
        header = QFrame()
        header.setStyleSheet("background: transparent; border-bottom: 1px solid rgba(255,255,255,0.08);")
        row = QHBoxLayout(header)
        row.setContentsMargins(16, 14, 16, 14)
        title = QLabel(title_text)
        title.setStyleSheet("font-size: 16px; font-weight: 700; color: #f7fbff;")
        row.addWidget(title)
        row.addStretch(1)
        if show_more:
            more = QLabel(self._t("dashboard.view_all"))
            more.setStyleSheet("font-size: 12px; color: #5da1ff;")
            row.addWidget(more)
        return header

    def _fill_table(self, table: QTableWidget, rows: list[tuple[str, ...]], table_type: str) -> None:
        table.verticalHeader().setVisible(False)
        table.setAlternatingRowColors(False)
        table.setShowGrid(True)
        table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        if table_type == "mt5_accounts":
            table.setSelectionMode(QAbstractItemView.SingleSelection)
            table.setSelectionBehavior(QAbstractItemView.SelectRows)
        else:
            table.setSelectionMode(QAbstractItemView.NoSelection)
        table.setFocusPolicy(Qt.NoFocus)
        table.horizontalHeader().setStretchLastSection(True)
        table.horizontalHeader().setDefaultSectionSize(110)
        table.verticalHeader().setDefaultSectionSize(42)

        for row_index, row_data in enumerate(rows):
            for col_index, value in enumerate(row_data):
                item = QTableWidgetItem(value)
                if value in {self._t("dashboard.buy"), self._t("dashboard.buy_limit"), self._t("dashboard.open")} or value.startswith("+"):
                    item.setForeground(QColor("#49df68"))
                elif value in {self._t("dashboard.sell"), self._t("dashboard.sell_limit")}:
                    item.setForeground(QColor("#ff5d5d"))
                elif value == self._t("dashboard.update"):
                    item.setForeground(QColor("#ffbe55"))
                elif value == self._t("dashboard.close"):
                    item.setForeground(QColor("#cfd8e8"))
                elif value in {self._t("dashboard.status_received"), self._t("dashboard.status_ignored")}:
                    item.setForeground(QColor("#ffbe55"))
                elif value in {self._t("dashboard.status_opened"), self._t("dashboard.status_updated"), self._t("dashboard.status_closed")}:
                    item.setForeground(QColor("#49df68"))
                elif value == self._t("dashboard.status_failed"):
                    item.setForeground(QColor("#ff5d5d"))
                elif value == self._t("dashboard.pending"):
                    item.setForeground(QColor("#ffbe55"))
                table.setItem(row_index, col_index, item)

    def _refresh_signals_table(self) -> None:
        table = self._widget_ref("signals_table")
        if table is None:
            return

        rows: list[tuple[str, ...]] = []
        for entry in self.signal_entries:
            signal = entry["signal"]
            rows.append(
                (
                    signal.received_at.strftime("%d/%m %H:%M"),
                    signal.source,
                    signal.symbol,
                    self._display_signal_type(signal),
                    self._format_number(signal.price),
                    self._format_number(signal.sl),
                    self._format_number(signal.tp),
                    self._display_signal_status(str(entry["status_code"])),
                )
            )

        table.clearContents()
        table.setRowCount(len(rows))
        self._fill_table(table, rows, "signal")

    def _refresh_positions_table(self) -> None:
        table = self._widget_ref("positions_table")
        if table is None:
            return

        rows: list[tuple[str, ...]] = []
        total_profit = 0.0
        for position in self.current_positions:
            total_profit += position.profit or 0.0
            rows.append(
                (
                    str(position.ticket),
                    position.symbol,
                    self._display_position_type(position),
                    f"{position.volume:.2f}",
                    self._format_number(position.price_open),
                    self._format_number(position.price_current),
                    self._display_position_last_column(position),
                )
            )

        table.clearContents()
        table.setRowCount(len(rows))
        self._fill_table(table, rows, "position")

        total_profit_label = self._widget_ref("total_profit_label")
        if total_profit_label is not None:
            total_profit_label.setText(self._t("dashboard.total_profit_value", value=self._format_signed_number(total_profit)))

    def _refresh_metrics_panel(self) -> None:
        values = {
            "balance": "--",
            "equity": "--",
            "profit": "--",
            "margin": "--",
            "free_margin": "--",
            "margin_level": "--",
            "leverage": "--",
        }
        account_context_label = self._widget_ref("account_context_label")
        selected_account = self._selected_mt5_account()
        if account_context_label is not None:
            if selected_account is not None:
                account_context_label.setText(
                    self._t("dashboard.mt5_accounts_current_context", account=selected_account.display_name)
                )
            else:
                account_context_label.setText(self._t("dashboard.account_context_default"))

        if self.account_snapshot is not None:
            values = {
                "balance": self._format_number(self.account_snapshot.balance),
                "equity": self._format_number(self.account_snapshot.equity),
                "profit": self._format_signed_number(self.account_snapshot.profit),
                "margin": self._format_number(self.account_snapshot.margin),
                "free_margin": self._format_number(self.account_snapshot.free_margin),
                "margin_level": f"{self.account_snapshot.margin_level:.2f}%",
                "leverage": f"1:{self.account_snapshot.leverage}",
            }
            if account_context_label is not None:
                account_context_label.setText(
                    self._t(
                        "dashboard.account_context_value",
                        login=self.account_snapshot.login,
                        server=self.account_snapshot.server,
                    )
                )

        self.metric_value_labels = {
            key: label
            for key, label in self.metric_value_labels.items()
            if isValid(label)
        }
        for key, label in self.metric_value_labels.items():
            label.setText(values.get(key, "--"))
            if key == "profit":
                color = "#49df68" if self.account_snapshot and self.account_snapshot.profit >= 0 else "#ff5d5d"
                label.setStyleSheet(f"font-size: 18px; font-weight: 700; color: {color};")

        mt5_card_detail_label = self._widget_ref("mt5_card_detail_label")
        if mt5_card_detail_label is not None:
            mt5_card_detail_label.setText(self._mt5_card_detail_text())
        mt5_card_status_label = self._widget_ref("mt5_card_status_label")
        if mt5_card_status_label is not None:
            mt5_status = self._t("dashboard.mt5_connected") if self.account_snapshot is not None else self._t("dashboard.mt5_loading")
            mt5_color = "#39d353" if self.account_snapshot is not None else "#ffbe55"
            mt5_card_status_label.setText(f"\u25cf {mt5_status}")
            mt5_card_status_label.setStyleSheet(f"color: {mt5_color}; font-size: 12px; font-weight: 700;")

    def _refresh_logs_panel(self) -> None:
        logs_body_layout = self._widget_ref("logs_body_layout")
        if logs_body_layout is None:
            return

        while logs_body_layout.count():
            item = logs_body_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()
                continue
            child_layout = item.layout()
            if child_layout is not None:
                while child_layout.count():
                    child_item = child_layout.takeAt(0)
                    child_widget = child_item.widget()
                    if child_widget is not None:
                        child_widget.deleteLater()

        for log_event in self.system_logs[:12]:
            logs_body_layout.addWidget(self._build_log_row_widget(log_event))

    def _build_log_row_widget(self, log_event: RuntimeLogEvent) -> QWidget:
        row_widget = QWidget()
        row = QHBoxLayout(row_widget)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(0)
        time = QLabel(log_event.timestamp.strftime("%d/%m %H:%M:%S"))
        time.setObjectName("LogTime")
        badge = QLabel(self._display_log_level(log_event.level))
        badge.setStyleSheet(
            f"color: {self._log_level_color(log_event.level)}; padding: 4px 8px; font-size: 10px; font-weight: 700;"
        )
        text = QLabel(self._lt(log_event.message))
        text.setObjectName("LogText")
        row.addWidget(time)
        row.addSpacing(8)
        row.addWidget(badge)
        row.addSpacing(10)
        row.addWidget(text, 1)
        return row_widget

    def _append_log(self, log_event: RuntimeLogEvent) -> None:
        self.system_logs.insert(0, log_event)
        self.system_logs = self.system_logs[:50]
        self._refresh_logs_panel()
        # Lưu vào file
        try:
            self.log_file_service.append(log_event)
        except Exception:
            pass  # Không để lỗi ghi file làm crash ứng dụng
        if self.current_view == "logs":
            self._load_available_log_files()
            self._refresh_selected_log_file()

    def _update_signal_status(self, message_id: int, status_code: str) -> None:
        for entry in self.signal_entries:
            if entry["message_id"] == message_id:
                entry["status_code"] = status_code
                break
        self._refresh_signals_table()

    def _display_signal_type(self, signal: ParsedSignal) -> str:
        if signal.action == "open":
            if signal.order_side == "buy" and signal.order_kind == "limit":
                return self._lt(self._t("dashboard.buy_limit"))
            if signal.order_side == "sell" and signal.order_kind == "limit":
                return self._lt(self._t("dashboard.sell_limit"))
            if signal.order_side == "buy":
                return self._lt(self._t("dashboard.buy"))
            return self._lt(self._t("dashboard.sell"))
        if signal.action == "update":
            return self._lt(self._t("dashboard.update"))
        if signal.action == "partial_close":
            return self._lt(self._t("dashboard.partial_close"))
        return self._lt(self._t("dashboard.close"))

    def _display_signal_status(self, status_code: str) -> str:
        status_text = {
            "received": self._t("dashboard.status_received"),
            "opened": self._t("dashboard.status_opened"),
            "updated": self._t("dashboard.status_updated"),
            "closed": self._t("dashboard.status_closed"),
            "partial_closed": self._t("dashboard.status_partial_closed"),
            "failed": self._t("dashboard.status_failed"),
            "ignored": self._t("dashboard.status_ignored"),
        }.get(status_code, status_code.upper())
        return self._lt(status_text)

    def _display_log_level(self, level: str) -> str:
        return {
            "info": self._t("dashboard.level_info"),
            "success": self._t("dashboard.level_success"),
            "warning": self._t("dashboard.level_warning"),
            "error": self._t("dashboard.level_error"),
        }.get(level, level.upper())

    @staticmethod
    def _log_level_color(level: str) -> str:
        return {
            "info": "#3b82f6",
            "success": "#22c55e",
            "warning": "#f59e0b",
            "error": "#ef4444",
        }.get(level, "#64748b")

    def _display_position_type(self, position: PositionSnapshot) -> str:
        if position.order_side == "buy" and position.order_kind == "limit":
            return self._t("dashboard.buy_limit")
        if position.order_side == "sell" and position.order_kind == "limit":
            return self._t("dashboard.sell_limit")
        if position.order_side == "buy":
            return self._t("dashboard.buy")
        return self._t("dashboard.sell")

    def _display_position_last_column(self, position: PositionSnapshot) -> str:
        if position.state == "pending":
            return self._t("dashboard.pending")
        return self._format_signed_number(position.profit)

    def _refresh_footer_clock(self) -> None:
        footer_time_label = self._widget_ref("footer_time_label")
        if footer_time_label is not None:
            footer_time_label.setText(datetime.now().strftime("%d/%m/%Y %H:%M:%S"))

    @staticmethod
    def _format_number(value: float | None) -> str:
        if value is None:
            return "--"
        return f"{value:,.3f}".rstrip("0").rstrip(".")

    @staticmethod
    def _format_signed_number(value: float | None) -> str:
        if value is None:
            return "--"
        prefix = "+" if value >= 0 else ""
        return f"{prefix}{value:,.2f}"

    @staticmethod
    def _make_log(level: str, message: str) -> RuntimeLogEvent:
        return RuntimeLogEvent(timestamp=datetime.now().astimezone(), level=level, message=message)

    def _build_logs_panel(self) -> QWidget:
        panel = QFrame()
        panel.setObjectName("Panel")
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(self._panel_header(self._t("dashboard.logs_title")))

        body = QVBoxLayout()
        body.setContentsMargins(16, 12, 16, 16)
        body.setSpacing(10)
        self.logs_body_layout = body
        wrapper = QWidget()
        wrapper.setLayout(body)
        layout.addWidget(wrapper)
        self._refresh_logs_panel()
        return panel

    def _cleanup_old_logs(self) -> None:
        """Xóa các file log cũ hơn 5 ngày"""
        try:
            if not self.settings.logs_dir.exists():
                return
            cutoff_date = date.today() - timedelta(days=5)
            for log_file in self.settings.logs_dir.glob("*.log"):
                if not log_file.is_file():
                    continue
                # Parse tên file YYYY-MM-DD.log
                try:
                    file_date_str = log_file.stem  # Lấy phần tên không có extension
                    file_date = datetime.strptime(file_date_str, "%Y-%m-%d").date()
                    if file_date < cutoff_date:
                        log_file.unlink()
                except (ValueError, OSError):
                    continue
        except Exception:
            pass  # Không để lỗi cleanup làm crash ứng dụng

    def _start_license_watchers(self) -> None:
        # Dọn dẹp logs cũ khi khởi động
        self._cleanup_old_logs()
        
        self.local_license_timer = QTimer(self)
        self.local_license_timer.setInterval(60_000)
        self.local_license_timer.timeout.connect(self._check_license_expiry_locally)
        self.local_license_timer.start()

        self.remote_license_timer = QTimer(self)
        self.remote_license_timer.setInterval(self.settings.license_remote_check_seconds * 1000)
        self.remote_license_timer.timeout.connect(self._poll_license_status)
        self.remote_license_timer.start()
        QTimer.singleShot(0, self._check_license_expiry_locally)

    def _check_license_expiry_locally(self) -> None:
        if self.license_locked:
            return

        status = (self.current_license.status or "").strip().lower()
        if status != "active":
            self._lock_due_to_license(
                self.current_license.message
                or self._t("license.check_status")
            )
            return

        expires_on = self.sheets_service.parse_expiry_date(self.current_license.expires_at)
        if expires_on is None:
            self._lock_due_to_license(self._t("sheets.invalid_expiry"))
            return

        days_remaining = (expires_on - date.today()).days
        self.current_license = LicenseInfo(
            telegram_id=self.current_license.telegram_id,
            phone=self.current_license.phone,
            expires_at=self.current_license.expires_at,
            status=self.current_license.status,
            role=self.current_license.role,
            note=self.current_license.note,
            is_valid=days_remaining >= 0,
            message=self.current_license.message,
            days_remaining=days_remaining,
        )
        self._update_license_card()

        if days_remaining < 0:
            self._lock_due_to_license(self._t("sheets.expired_on", date=self.current_license.expires_at))

    def _poll_license_status(self) -> None:
        if self.license_poll_in_progress or not self.current_license.telegram_id:
            return

        self.license_poll_in_progress = True
        future = self.license_executor.submit(self.sheets_service.get_license_info, self.current_license.telegram_id)
        future.add_done_callback(lambda completed: self.license_result_queue.put(completed))

    def _after_license_polled(self, future: Future) -> None:
        self.license_poll_in_progress = False
        try:
            license_info = future.result()
        except Exception:
            return

        was_admin = self._is_admin()
        self.current_license = license_info
        self.context["license_expires_at"] = license_info.expires_at
        self.context["license_status"] = license_info.status
        self.context["license_role"] = license_info.role
        self.context["license_note"] = license_info.note
        self.context["license_message"] = license_info.message
        self.context["license_days_remaining"] = "" if license_info.days_remaining is None else str(license_info.days_remaining)
        self._handle_license_role_change(was_admin)
        self._update_license_card()

        if self.license_locked and self._is_license_recoverable(license_info):
            self._unlock_due_to_license_recovered()
            return

        if not license_info.is_valid:
            self._lock_due_to_license(license_info.message)
            return

        self._check_license_expiry_locally()

    def _handle_license_role_change(self, was_admin: bool) -> None:
        if was_admin == self._is_admin():
            return

        if self._is_admin():
            self.context["mt5_terminal_path"] = self.user_mt5_terminal_path
            self._bootstrap_mt5_accounts()
        else:
            self.selected_mt5_account_key = ""
            self.context["selected_mt5_account_key"] = ""
            self.context["mt5_terminal_path"] = self.user_mt5_terminal_path
            self.mt5_accounts = []
            if self.current_view == "mt5_accounts":
                self.current_view = "dashboard"

        self.account_snapshot = None
        self.current_positions = []
        self.mt5_ping_ms = None
        self.last_balance_sync_date = None
        self.last_balance_sync_attempt_date = None

        if not self.license_locked:
            self._reset_dashboard_widget_refs()
            self._reset_lock_widget_refs()
            self.dashboard_shell = self._build_dashboard_shell()
            self.setCentralWidget(self.dashboard_shell)
            self._load_daily_pl_history()
            self._refresh_mt5_state()

    def _is_license_recoverable(self, license_info: LicenseInfo) -> bool:
        if (license_info.status or "").strip().lower() != "active":
            return False
        expires_on = self.sheets_service.parse_expiry_date(license_info.expires_at)
        if expires_on is None:
            return False
        return (expires_on - date.today()).days >= 0

    def _unlock_due_to_license_recovered(self) -> None:
        self.license_locked = False
        self.auto_trading_enabled = self.auto_trading_before_license_lock
        if hasattr(self, "local_license_timer") and not self.local_license_timer.isActive():
            self.local_license_timer.start()
        if hasattr(self, "remote_license_timer") and not self.remote_license_timer.isActive():
            self.remote_license_timer.start()
        if hasattr(self, "signal_event_timer") and not self.signal_event_timer.isActive():
            self.signal_event_timer.start()
        if hasattr(self, "mt5_refresh_timer") and not self.mt5_refresh_timer.isActive():
            self.mt5_refresh_timer.start()
        if self.auto_trading_enabled:
            if self.signal_listener is None:
                self.signal_listener = TelegramSignalListenerService(
                    self.settings,
                    self.context.get("telegram_phone", ""),
                )
            self.signal_listener.start()
        self._reset_dashboard_widget_refs()
        self._reset_lock_widget_refs()
        self.setWindowTitle(self._t("app.title_dashboard"))
        self.dashboard_shell = self._build_dashboard_shell()
        self.setCentralWidget(self.dashboard_shell)
        self._append_log(self._make_log("success", self._t("license.recovered")))
        QTimer.singleShot(0, self._poll_runtime_events)
        QTimer.singleShot(0, self._refresh_mt5_state)
        QTimer.singleShot(0, self._check_license_expiry_locally)

    def _update_license_card(self) -> None:
        license_status_label = self._widget_ref("license_status_label")
        license_detail_label = self._widget_ref("license_detail_label")
        license_primary_label = self._widget_ref("license_primary_label")
        license_badge_label = self._widget_ref("license_badge_label")
        license_note_label = self._widget_ref("license_note_label")
        license_icon_box = self._widget_ref("license_icon_box")
        if (
            license_status_label is None
            or license_detail_label is None
            or license_primary_label is None
            or license_badge_label is None
            or license_note_label is None
            or license_icon_box is None
        ):
            return

        state = self._license_card_state(self.current_license)
        accent_color = state["accent_color"]
        license_icon_box.setStyleSheet(
            "background: qlineargradient("
            f"x1:0,y1:0,x2:1,y2:1,stop:0 {accent_color}, stop:1 rgba(255,255,255,0.08));"
            "border-radius: 16px;"
        )
        license_icon_box.setPixmap(fluent_pixmap("shield", color="#ffffff", size=26))
        license_primary_label.setText(state["primary"])
        license_status_label.setText(f"\u25cf {state['status_text']}")
        license_status_label.setStyleSheet(
            f"color: {state['status_color']}; font-size: 12px; font-weight: 700;"
        )
        license_detail_label.setText(state["detail"])
        license_note_label.setText(state["note"])
        license_badge_label.setText(state["badge_text"])
        license_badge_label.setStyleSheet(
            "padding: 3px 8px; font-size: 10px; font-weight: 700;"
            f"color: {state['badge_text_color']};"
        )

    def _build_license_lock_screen(self, message: str) -> QWidget:
        shell = QWidget()
        layout = QVBoxLayout(shell)
        layout.setContentsMargins(40, 40, 40, 40)
        layout.setSpacing(24)

        layout.addStretch(1)

        card = QFrame()
        card.setObjectName("Panel")
        card_layout = QVBoxLayout(card)
        card_layout.setContentsMargins(42, 36, 42, 36)
        card_layout.setSpacing(14)

        logo = QLabel()
        logo.setAlignment(Qt.AlignCenter)
        pix = QPixmap(str(self.settings.logo_image_path))
        if not pix.isNull():
            logo.setPixmap(pix.scaled(120, 120, Qt.KeepAspectRatio, Qt.SmoothTransformation))
        card_layout.addWidget(logo)

        self.lock_title_label = QLabel()
        self.lock_title_label.setAlignment(Qt.AlignCenter)
        self.lock_title_label.setStyleSheet("font-size: 28px; font-weight: 800; color: #f7fbff;")
        card_layout.addWidget(self.lock_title_label)

        self.lock_message_label = QLabel(message)
        self.lock_message_label.setAlignment(Qt.AlignCenter)
        self.lock_message_label.setWordWrap(True)
        self.lock_message_label.setStyleSheet("font-size: 14px; color: #d8e4f5;")
        card_layout.addWidget(self.lock_message_label)

        self.lock_expiry_label = QLabel()
        self.lock_expiry_label.setAlignment(Qt.AlignCenter)
        self.lock_expiry_label.setStyleSheet("font-size: 13px; color: #ffbe55; font-weight: 700;")
        card_layout.addWidget(self.lock_expiry_label)

        self.lock_note_label = QLabel()
        self.lock_note_label.setAlignment(Qt.AlignCenter)
        self.lock_note_label.setWordWrap(True)
        self.lock_note_label.setStyleSheet("font-size: 12px; color: #9fb2cc;")
        card_layout.addWidget(self.lock_note_label)

        account_info = QLabel(
            "\n".join(
                [
                    self._t("license.lock_tg_id", id=self.current_license.telegram_id or self.context.get("telegram_id", "")),
                    self._t("license.lock_phone", phone=self.current_license.phone or self.context.get("telegram_phone", "")),
                    self._t(
                        "license.lock_status",
                        status=(self.current_license.status or "").upper() or self._t("license.check_primary"),
                    ),
                ]
            )
        )
        account_info.setAlignment(Qt.AlignCenter)
        account_info.setStyleSheet(
            "margin-top: 8px; padding: 14px 16px; "
            "color: #d7e2f3; font-size: 12px;"
        )
        card_layout.addWidget(account_info)

        button_row = QHBoxLayout()
        button_row.setSpacing(12)
        close_button = QPushButton(self._t("license.close_app"))
        close_button.setObjectName("TopButton")
        close_button.clicked.connect(self.close)
        button_row.addStretch(1)
        button_row.addWidget(close_button)
        button_row.addStretch(1)
        card_layout.addLayout(button_row)

        layout.addWidget(card, 0, Qt.AlignCenter)
        layout.addStretch(1)
        self._update_lock_screen(message)
        return shell

    def _update_lock_screen(self, message: str) -> None:
        lock_title_label = self._widget_ref("lock_title_label")
        lock_message_label = self._widget_ref("lock_message_label")
        lock_expiry_label = self._widget_ref("lock_expiry_label")
        lock_note_label = self._widget_ref("lock_note_label")
        if lock_title_label is None or lock_message_label is None or lock_expiry_label is None or lock_note_label is None:
            return

        status = (self.current_license.status or "").strip().lower()
        if status == "blocked":
            title = self._t("license.lock_title_blocked")
        elif status == "expired":
            title = self._t("license.lock_title_expired")
        elif status == "pending":
            title = self._t("license.lock_title_pending")
        else:
            title = self._t("license.lock_title_invalid")

        lock_title_label.setText(title)
        lock_message_label.setText(message)
        lock_expiry_label.setText(
            self._t("license.lock_expiry", date=self.current_license.expires_at or self._t("license.no_expiry"))
        )
        lock_note_label.setText(
            self.current_license.note
            or self._t("license.contact_admin")
        )

    def _lock_due_to_license(self, message: str) -> None:
        if self.license_locked:
            return

        self.license_locked = True
        self.auto_trading_before_license_lock = self.auto_trading_enabled
        if hasattr(self, "local_license_timer"):
            self.local_license_timer.stop()
        if hasattr(self, "mt5_refresh_timer"):
            self.mt5_refresh_timer.stop()
        if self.signal_listener is not None:
            self.signal_listener.stop()
        self._reset_dashboard_widget_refs()
        self._reset_lock_widget_refs()
        self.setWindowTitle(self._t("app.title_license"))
        self.setCentralWidget(self._build_license_lock_screen(message))

    def closeEvent(self, event) -> None:
        if hasattr(self, "local_license_timer"):
            self.local_license_timer.stop()
        if hasattr(self, "remote_license_timer"):
            self.remote_license_timer.stop()
        if hasattr(self, "signal_event_timer"):
            self.signal_event_timer.stop()
        if hasattr(self, "mt5_refresh_timer"):
            self.mt5_refresh_timer.stop()
        if hasattr(self, "metrics_timer"):
            self.metrics_timer.stop()
        if hasattr(self, "footer_clock_timer"):
            self.footer_clock_timer.stop()
        if self.signal_listener is not None:
            self.signal_listener.stop()
        self.license_executor.shutdown(wait=False, cancel_futures=True)
        self.runtime_executor.shutdown(wait=False, cancel_futures=True)
        self.mt5_trade_executor.shutdown(wait=False, cancel_futures=True)
        super().closeEvent(event)

    def _build_footer(self) -> QWidget:
        footer = QFrame()
        footer.setObjectName("Footer")
        row = QHBoxLayout(footer)
        row.setContentsMargins(16, 10, 16, 10)
        row.setSpacing(20)

        left = QLabel("--")
        left.setStyleSheet("color: #c9d4e8; font-size: 12px;")
        self.footer_time_label = left
        status = QLabel(self._t("dashboard.footer_status"))
        status.setStyleSheet("color: #49df68; font-size: 12px; font-weight: 600;")
        row.addWidget(left)
        row.addWidget(status)
        row.addStretch(1)

        for metric_key, label, value, color in (
            ("ping", self._t("dashboard.footer_ping"), "--", "#49df68"),
            ("cpu", self._t("dashboard.footer_cpu"), "--", "#c9d4e8"),
            ("ram", self._t("dashboard.footer_ram"), "--", "#c9d4e8"),
            ("logs", self._t("dashboard.footer_logs"), "--", "#c9d4e8"),
            ("db", self._t("dashboard.footer_db"), "--", "#c9d4e8"),
        ):
            text = QLabel(f"{label}: ")
            text.setStyleSheet("color: #93a7c3; font-size: 12px;")
            val = QLabel(value)
            val.setStyleSheet(f"color: {color}; font-size: 12px; font-weight: 700;")
            self.footer_metrics_labels[metric_key] = val
            row.addWidget(text)
            row.addWidget(val)
        self._refresh_footer_clock()
        self._refresh_system_metrics()
        return footer


def run_dashboard(settings: AppSettings, context: dict[str, str]) -> bool:
    app = QApplication.instance() or QApplication(sys.argv)
    app.setFont(QFont("Segoe UI", 10))
    if settings.app_icon_path is not None and settings.app_icon_path.exists():
        app.setWindowIcon(QIcon(str(settings.app_icon_path)))
    window = DashboardWindow(settings, context)
    window.showMaximized()
    app.exec()
    return window.logout_requested
