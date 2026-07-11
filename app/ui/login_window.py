from __future__ import annotations

import json
import tkinter as tk
from concurrent.futures import Future, ThreadPoolExecutor
from pathlib import Path
from tkinter import filedialog
from typing import Any, Callable, Optional

from PIL import Image, ImageTk

from app.config.settings import AppSettings
from app.i18n import normalize_language, set_language, tr
from app.services.app_state import AppState, AppStateService
from app.services.google_sheets import GoogleSheetsError, GoogleSheetsService, LicenseInfo
from app.services.mt5_account_service import MT5AccountConfig, MT5AccountService
from app.services.mt5_launcher import MT5LauncherError, MT5LauncherService
from app.services.telegram_auth import (
    AuthResult,
    AuthenticatedUser,
    TelegramAuthError,
    TelegramAuthService,
)


class LoginWindow:
    CARD_BG = "#111111"
    CARD_BORDER = "#8E6A2F"
    PANEL_BG = "#1A1A1A"
    INPUT_BG = "#181818"
    INPUT_BORDER = "#3E321C"
    TEXT_PRIMARY = "#F1D08B"
    TEXT_SECONDARY = "#A79A87"
    TEXT_MUTED = "#756C61"
    SUCCESS_BG = "#162116"
    SUCCESS_BORDER = "#3B6A3F"
    PRIMARY_BUTTON_BG = "#D3AA58"
    PRIMARY_BUTTON_ACTIVE = "#E1BB6F"
    PRIMARY_BUTTON_TEXT = "#17130D"
    SECONDARY_BUTTON_BG = "#24201A"
    SECONDARY_BUTTON_ACTIVE = "#302A22"
    SECONDARY_BUTTON_TEXT = "#D5B06A"
    FLASH_BG = "#060C16"
    FLASH_TRACK = "#13243C"
    FLASH_FILL = "#2F7EF7"

    def __init__(self, settings: AppSettings) -> None:
        self.settings = settings
        self.telegram_service = TelegramAuthService(
            settings.sessions_dir,
            settings.telegram_api_id,
            settings.telegram_api_hash,
        )
        self.sheets_service = GoogleSheetsService(settings)
        self.mt5_account_service = MT5AccountService(settings.mt5_accounts_db_path)
        self.mt5_launcher = MT5LauncherService()
        self.app_state_service = AppStateService(settings.app_state_path)
        self.app_state = self.app_state_service.load()
        self.executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="telegram-auth")

        self.current_user: Optional[AuthenticatedUser] = None
        self.current_license: Optional[LicenseInfo] = None
        self.current_screen = "flash"
        self.current_step = "phone"
        self.current_language = normalize_language(self.app_state.language)
        set_language(self.current_language)
        self.dashboard_context: Optional[dict[str, str]] = None

        self.root = tk.Tk()
        self.root.title(tr("app.title_login"))
        self.root.geometry("1220x780")
        self.root.minsize(980, 680)
        self.root.configure(bg="#070707")
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)
        self._maximize_window()

        self.phone_var = tk.StringVar()
        self.code_var = tk.StringVar()
        self.password_var = tk.StringVar()
        self.mt5_path_var = tk.StringVar(value=self.app_state.mt5_terminal_path)
        self.status_var = tk.StringVar(value=tr("login.initial_status"))
        self.account_var = tk.StringVar(value="")
        self.step_var = tk.StringVar(value=tr("login.step_phone"))
        self.helper_var = tk.StringVar(value=tr("login.helper_default"))
        self.main_title_var = tk.StringVar(value=self._t("dashboard.title"))
        self.main_status_var = tk.StringVar(value=self._t("mt5.status_default"))

        self.background_image = Image.open(self.settings.background_image_path)
        self.logo_image = Image.open(self.settings.logo_image_path)
        self.background_photo: Optional[ImageTk.PhotoImage] = None
        self.logo_photo: Optional[ImageTk.PhotoImage] = None
        self.flash_photo: Optional[ImageTk.PhotoImage] = None
        self.flash_photo_size: tuple[int, int] | None = None
        self.flash_animation = self._load_flash_animation()
        self.flash_animation_frame = 0.0
        self.background_item = None
        self.overlay_item = None
        self.card_window = None
        self.current_card: Optional[tk.Frame] = None
        self.flash_loading_active = False
        self.flash_progress = 0
        self._bg_size: tuple[int, int] | None = None
        self._resize_after_id: str | None = None

        self.canvas = tk.Canvas(self.root, highlightthickness=0, bd=0, bg="#070707")
        self.canvas.pack(fill="both", expand=True)
        self.root.bind("<Configure>", self._on_window_resize)

        self._load_logo()
        self._apply_window_icon()
        self._show_flash_screen()
        self.root.after(120, self._start_from_flash)

    def run(self) -> Optional[dict[str, str]]:
        self.root.mainloop()
        return self.dashboard_context

    def _t(self, key: str, **kwargs) -> str:
        return tr(key, **kwargs)

    def _maximize_window(self) -> None:
        try:
            self.root.state("zoomed")
        except tk.TclError:
            self.root.attributes("-zoomed", True)

    def _toggle_language(self) -> None:
        next_language = "en" if self.current_language == "vi" else "vi"
        self.current_language = normalize_language(next_language)
        set_language(self.current_language)
        if self.current_license is not None:
            self.current_license = self.sheets_service.describe_license(
                telegram_id=self.current_license.telegram_id,
                phone=self.current_license.phone,
                expires_at=self.current_license.expires_at,
                status=self.current_license.status,
                role=self.current_license.role,
                note=self.current_license.note,
            )
            self.status_var.set(self.current_license.message)
        if self.current_user is not None:
            self.account_var.set(self._format_current_user(prefix=self._t("common.account_logged_in")))
        self._save_app_state(language=self.current_language)
        self._update_window_title()
        self._rebuild_current_screen()

    def _update_window_title(self) -> None:
        if self.current_screen == "mt5_setup":
            self.root.title(self._t("app.title_mt5"))
        else:
            self.root.title(self._t("app.title_login"))

    def _rebuild_current_screen(self) -> None:
        current_status = self.status_var.get()
        if self.current_screen == "mt5_setup":
            self._show_mt5_setup_screen(current_status)
            return

        self._show_login_screen()
        self._set_step(self.current_step)
        self.status_var.set(current_status)

    def _on_window_resize(self, event=None) -> None:
        if event is not None and event.widget is not self.root:
            return
        if self._resize_after_id is not None:
            self.root.after_cancel(self._resize_after_id)
        self._resize_after_id = self.root.after(80, self._apply_window_resize)

    def _apply_window_resize(self) -> None:
        self._resize_after_id = None
        if self.current_screen == "flash":
            self._render_flash_screen()
            return
        self._refresh_background()

    def _position_card(self) -> None:
        if self.card_window is None:
            return
        width = max(self.root.winfo_width(), 980)
        height = max(self.root.winfo_height(), 680)
        self.canvas.coords(self.card_window, width * 0.68, height * 0.5)

    def _show_flash_screen(self) -> None:
        self.current_screen = "flash"
        self.root.title(self._t("app.title_login"))

        if self.current_card is not None:
            self.current_card.destroy()
            self.current_card = None
        if self.card_window is not None:
            self.canvas.delete(self.card_window)
            self.card_window = None

        self.flash_loading_active = True
        self.flash_progress = 2
        self.flash_animation_frame = float(self.flash_animation.get("ip", 0)) if self.flash_animation else 0.0
        self._render_flash_screen()
        self.root.after(60, self._tick_flash_loading)

    def _start_from_flash(self) -> None:
        if self.app_state.telegram_phone:
            self.phone_var.set(self.app_state.telegram_phone)
            self.status_var.set(self._t("login.restore_status"))
            self._run_in_background(
                lambda: self.telegram_service.restore_session(self.app_state.telegram_phone),
                self._after_restore_session_from_flash,
            )
            return

        self.root.after(800, lambda: self._finish_flash_and_show_login())

    def _tick_flash_loading(self) -> None:
        if not self.flash_loading_active or self.current_screen != "flash":
            return
        self.flash_progress = min(92, self.flash_progress + 2)
        if self.flash_animation:
            first_frame = float(self.flash_animation.get("ip", 0))
            last_frame = float(self.flash_animation.get("op", first_frame + 1))
            frame_rate = float(self.flash_animation.get("fr", 30))
            duration = max(1.0, last_frame - first_frame)
            self.flash_animation_frame = first_frame + (
                (self.flash_animation_frame - first_frame + frame_rate * 0.06) % duration
            )
        self._render_flash_screen()
        self.root.after(60, self._tick_flash_loading)

    def _render_flash_screen(self) -> None:
        width = max(self.root.winfo_width(), 980)
        height = max(self.root.winfo_height(), 680)

        self.canvas.config(width=width, height=height, bg=self.FLASH_BG)
        self.canvas.delete("all")
        self.background_item = None
        self.overlay_item = None

        flash_source = self.settings.flash_image_path if self.settings.flash_image_path.exists() else self.settings.logo_image_path
        try:
            if self.flash_photo is None or self.flash_photo_size != (width, height):
                with Image.open(flash_source) as source_image:
                    flash_image = source_image.convert("RGB")
                # Full-screen cover (crop center) so splash background always fills the screen.
                src_w, src_h = flash_image.size
                scale = max(width / src_w, height / src_h)
                resized_w = max(1, int(src_w * scale))
                resized_h = max(1, int(src_h * scale))
                resized = flash_image.resize((resized_w, resized_h), Image.LANCZOS)
                left = max(0, (resized_w - width) // 2)
                top = max(0, (resized_h - height) // 2)
                covered = resized.crop((left, top, left + width, top + height))
                self.flash_photo = ImageTk.PhotoImage(covered)
                self.flash_photo_size = (width, height)
            self.canvas.create_image(0, 0, image=self.flash_photo, anchor="nw")
        except OSError:
            self.canvas.create_rectangle(0, 0, width, height, fill=self.FLASH_BG, outline="")

        self._draw_flash_loading_animation(width, height)

        self.canvas.create_text(
            width - 16,
            height - 16,
            text=self.settings.app_version,
            fill="#A8BAD7",
            font=("Segoe UI", 10),
            anchor="se",
        )

    def _load_flash_animation(self) -> dict[str, Any] | None:
        path = self.settings.flash_loading_animation_path
        try:
            with path.open("r", encoding="utf-8") as animation_file:
                data = json.load(animation_file)
        except (OSError, json.JSONDecodeError):
            return None
        return data if isinstance(data, dict) else None

    def _draw_flash_loading_animation(self, width: int, height: int) -> None:
        animation = self.flash_animation
        if not animation:
            return

        source_width = max(1.0, float(animation.get("w", 500)))
        source_height = max(1.0, float(animation.get("h", 500)))
        display_size = max(140.0, min(200.0, min(width, height) * 0.22))
        scale = display_size / max(source_width, source_height)
        origin_x = (width - source_width * scale) / 2
        origin_y = height - source_height * scale - 28

        for layer in reversed(animation.get("layers", [])):
            if not isinstance(layer, dict) or layer.get("ty") != 4:
                continue
            ellipse_size, fill_color = self._lottie_ellipse_style(layer)
            position = self._lottie_position_at_frame(layer, self.flash_animation_frame)
            if ellipse_size is None or position is None:
                continue

            center_x = origin_x + position[0] * scale
            center_y = origin_y + position[1] * scale
            radius_x = ellipse_size[0] * scale / 2
            radius_y = ellipse_size[1] * scale / 2
            self.canvas.create_oval(
                center_x - radius_x,
                center_y - radius_y,
                center_x + radius_x,
                center_y + radius_y,
                fill=fill_color,
                outline="",
            )

    @staticmethod
    def _lottie_ellipse_style(layer: dict[str, Any]) -> tuple[tuple[float, float] | None, str]:
        ellipse_size: tuple[float, float] | None = None
        fill_color = "#F17D11"
        for shape_group in layer.get("shapes", []):
            for item in shape_group.get("it", []):
                if item.get("ty") == "el":
                    values = item.get("s", {}).get("k", [])
                    if len(values) >= 2:
                        ellipse_size = (float(values[0]), float(values[1]))
                elif item.get("ty") == "fl":
                    values = item.get("c", {}).get("k", [])
                    if len(values) >= 3:
                        rgb = [max(0, min(255, round(float(value) * 255))) for value in values[:3]]
                        fill_color = "#{:02X}{:02X}{:02X}".format(*rgb)
        return ellipse_size, fill_color

    @staticmethod
    def _lottie_position_at_frame(layer: dict[str, Any], frame: float) -> tuple[float, float] | None:
        position_data = layer.get("ks", {}).get("p", {})
        keyframes = position_data.get("k", [])
        if not position_data.get("a"):
            if len(keyframes) >= 2:
                return float(keyframes[0]), float(keyframes[1])
            return None
        if not keyframes:
            return None

        if frame <= float(keyframes[0].get("t", 0)):
            values = keyframes[0].get("s", [])
            return (float(values[0]), float(values[1])) if len(values) >= 2 else None

        for index, current in enumerate(keyframes[:-1]):
            following = keyframes[index + 1]
            start_frame = float(current.get("t", 0))
            end_frame = float(following.get("t", start_frame + 1))
            if frame >= end_frame:
                continue
            start_values = current.get("s", [])
            end_values = following.get("s", start_values)
            if len(start_values) < 2 or len(end_values) < 2:
                return None
            progress = max(0.0, min(1.0, (frame - start_frame) / max(1.0, end_frame - start_frame)))
            eased = progress * progress * (3.0 - 2.0 * progress)
            return (
                float(start_values[0]) + (float(end_values[0]) - float(start_values[0])) * eased,
                float(start_values[1]) + (float(end_values[1]) - float(start_values[1])) * eased,
            )

        values = keyframes[-1].get("s", [])
        return (float(values[0]), float(values[1])) if len(values) >= 2 else None

    def _finish_flash_and_show_login(self, status_message: str | None = None) -> None:
        self.flash_loading_active = False
        self.flash_progress = 100
        self._render_flash_screen()

        def show_login() -> None:
            self._show_login_screen()
            if status_message:
                self.status_var.set(status_message)
            self._set_step("phone")
            self.phone_field["entry"].focus_set()

        self.root.after(160, show_login)

    def _after_restore_session_from_flash(self, result: AuthResult) -> None:
        if result.status == "restored" and result.user is not None:
            self.current_user = result.user
            self._save_app_state(telegram_phone=result.user.phone or self.phone_var.get().strip())
            self.flash_progress = 100
            self._render_flash_screen()
            self._sync_user_to_sheet(result.user, result.message)
            return

        self._finish_flash_and_show_login(result.message)

    def _build_language_switch(self, parent: tk.Frame) -> None:
        switch_row = tk.Frame(parent, bg=self.CARD_BG)
        switch_row.pack(fill="x")
        button = tk.Button(
            switch_row,
            text=self._t("common.switch_language"),
            command=self._toggle_language,
            bd=0,
            relief="flat",
            cursor="hand2",
            padx=12,
            pady=6,
            font=("Segoe UI Semibold", 9),
            bg="#1D1710",
            fg=self.TEXT_PRIMARY,
            activebackground="#2A2217",
            activeforeground=self.TEXT_PRIMARY,
        )
        button.pack(anchor="ne")

    def _build_card(self, width: int = 520, padding_x: int = 40, padding_y: int = 28) -> tk.Frame:
        card = tk.Frame(
            self.canvas,
            bg=self.CARD_BG,
            highlightbackground=self.CARD_BORDER,
            highlightthickness=1,
            padx=padding_x,
            pady=padding_y,
            width=width,
        )
        return card

    def _mount_card(self, card: tk.Frame) -> None:
        if self.card_window is None:
            self.card_window = self.canvas.create_window(0, 0, window=card, anchor="center")
        else:
            self.canvas.itemconfigure(self.card_window, window=card)

        if self.current_card is not None and self.current_card is not card:
            self.current_card.destroy()
        self.current_card = card
        self._refresh_background()

    def _show_login_screen(self) -> None:
        self.current_screen = "login"
        card = self._build_card(width=560)
        self._build_language_switch(card)

        self.logo_label = tk.Label(card, image=self.logo_photo, bg=self.CARD_BG, bd=0, highlightthickness=0)
        self.logo_label.pack(pady=(4, 12))

        self.badge_label = tk.Label(
            card,
            textvariable=self.step_var,
            bg="#1D1710",
            fg=self.TEXT_PRIMARY,
            padx=14,
            pady=5,
            font=("Segoe UI Semibold", 9),
        )
        self.badge_label.pack(pady=(4, 12))

        self.title_label = tk.Label(
            card,
            text=self._t("login.title"),
            bg=self.CARD_BG,
            fg=self.TEXT_PRIMARY,
            font=("Segoe UI Semibold", 28),
        )
        self.title_label.pack()

        self.subtitle_label = tk.Label(
            card,
            text=self._t("login.subtitle"),
            bg=self.CARD_BG,
            fg=self.TEXT_SECONDARY,
            font=("Segoe UI", 13),
        )
        self.subtitle_label.pack(pady=(6, 6))

        self.helper_label = tk.Label(
            card,
            textvariable=self.helper_var,
            bg=self.CARD_BG,
            fg=self.TEXT_MUTED,
            font=("Segoe UI", 10),
            wraplength=440,
            justify="center",
        )
        self.helper_label.pack(pady=(0, 20))

        form_frame = tk.Frame(card, bg=self.CARD_BG)
        form_frame.pack(fill="x")

        self.phone_field = self._create_field(form_frame, self._t("login.phone_label"), self.phone_var)
        self.phone_field["frame"].pack(fill="x", pady=(0, 12))

        self.code_field = self._create_field(form_frame, self._t("login.code_label"), self.code_var)
        self.code_field["frame"].pack(fill="x", pady=(0, 12))

        self.password_field = self._create_field(form_frame, self._t("login.password_label"), self.password_var, show="*")
        self.password_field["frame"].pack(fill="x", pady=(0, 8))

        self.button_row = tk.Frame(card, bg=self.CARD_BG)
        self.button_row.pack(fill="x", pady=(16, 8))
        self.button_row.grid_columnconfigure(0, weight=1)
        self.button_row.grid_columnconfigure(1, weight=1)

        self.send_button = self._create_button(self.button_row, self._t("login.send_button"), self._handle_send_code, primary=True)
        self.send_button.grid(row=0, column=0, sticky="ew", padx=(0, 8))

        self.verify_button = self._create_button(self.button_row, self._t("login.verify_code_button"), self._handle_verify_code, primary=True)
        self.verify_button.grid(row=0, column=0, sticky="ew", padx=(0, 8))

        self.password_button = self._create_button(
            self.button_row,
            self._t("login.verify_password_button"),
            self._handle_verify_password,
            primary=True,
        )
        self.password_button.grid(row=0, column=0, sticky="ew", padx=(0, 8))

        self.reset_button = self._create_button(self.button_row, self._t("login.reset_button"), self._reset_form, primary=False)
        self.reset_button.grid(row=0, column=1, sticky="ew")

        self.status_box = tk.Frame(
            card,
            bg=self.PANEL_BG,
            highlightbackground="#2A241C",
            highlightthickness=1,
            padx=14,
            pady=12,
        )
        self.status_box.pack(fill="x", pady=(10, 8))

        self.status_label = tk.Label(
            self.status_box,
            textvariable=self.status_var,
            bg=self.PANEL_BG,
            fg=self.TEXT_SECONDARY,
            font=("Segoe UI", 10),
            justify="left",
            wraplength=440,
        )
        self.status_label.pack(anchor="w")

        self.account_box = tk.Frame(
            card,
            bg=self.SUCCESS_BG,
            highlightbackground=self.SUCCESS_BORDER,
            highlightthickness=1,
            padx=14,
            pady=12,
        )
        self.account_label = tk.Label(
            self.account_box,
            textvariable=self.account_var,
            bg=self.SUCCESS_BG,
            fg="#CDE8BB",
            font=("Consolas", 10),
            justify="left",
            wraplength=440,
        )
        self.account_label.pack(anchor="w")

        footer_line = tk.Frame(card, bg="#30291E", height=1)
        footer_line.pack(fill="x", pady=(18, 12))

        footer_label = tk.Label(
            card,
            text=self._t("login.footer"),
            bg=self.CARD_BG,
            fg=self.TEXT_MUTED,
            font=("Segoe UI", 9),
            justify="center",
        )
        footer_label.pack()

        self._mount_card(card)
        self._set_step(self.current_step)

    def _attempt_restore_session(self) -> None:
        if self.current_screen != "login" or not self.app_state.telegram_phone:
            return

        self.status_var.set(self._t("login.restore_status"))
        self._set_busy(True)
        self._run_in_background(
            lambda: self.telegram_service.restore_session(self.app_state.telegram_phone),
            self._after_restore_session,
        )

    def _show_mt5_setup_screen(self, status_message: Optional[str] = None) -> None:
        self.flash_loading_active = False
        if status_message:
            self.status_var.set(status_message)
        elif self.current_screen != "mt5_setup":
            self.status_var.set(self._t("mt5.status_default"))

        if self.current_screen == "mt5_setup" and self.current_card is not None and self.current_card.winfo_exists():
            self.root.title(self._t("app.title_mt5"))
            self._position_card()
            if self.mt5_path_entry is not None and self.mt5_path_entry.winfo_exists():
                self.mt5_path_entry.focus_set()
            return

        self.current_screen = "mt5_setup"
        self.root.title(self._t("app.title_mt5"))

        card = self._build_card(width=620, padding_x=44, padding_y=34)
        self._build_language_switch(card)

        logo_label = tk.Label(card, image=self.logo_photo, bg=self.CARD_BG, bd=0, highlightthickness=0)
        logo_label.pack(pady=(0, 14))

        badge = tk.Label(
            card,
            text=self._t("mt5.badge"),
            bg="#1D1710",
            fg=self.TEXT_PRIMARY,
            padx=14,
            pady=5,
            font=("Segoe UI Semibold", 9),
        )
        badge.pack(pady=(0, 14))

        title = tk.Label(
            card,
            text=self._t("mt5.title"),
            bg=self.CARD_BG,
            fg=self.TEXT_PRIMARY,
            font=("Segoe UI Semibold", 24),
        )
        title.pack()

        subtitle = tk.Label(
            card,
            text=self._t("mt5.subtitle"),
            bg=self.CARD_BG,
            fg=self.TEXT_SECONDARY,
            font=("Segoe UI", 11),
            wraplength=500,
            justify="center",
        )
        subtitle.pack(pady=(8, 22))

        account_panel = tk.Frame(
            card,
            bg=self.PANEL_BG,
            highlightbackground="#2A241C",
            highlightthickness=1,
            padx=16,
            pady=12,
        )
        account_panel.pack(fill="x", pady=(0, 16))

        account_label = tk.Label(
            account_panel,
            text=self._format_current_user(prefix=self._t("common.account_prefix")),
            bg=self.PANEL_BG,
            fg=self.TEXT_SECONDARY,
            font=("Consolas", 10),
            justify="left",
            wraplength=500,
        )
        account_label.pack(anchor="w")

        field = self._create_field(card, self._t("mt5.path_label"), self.mt5_path_var)
        field["frame"].pack(fill="x", pady=(0, 14))
        self.mt5_path_entry = field["entry"]

        browse_row = tk.Frame(card, bg=self.CARD_BG)
        browse_row.pack(fill="x", pady=(0, 8))
        browse_row.grid_columnconfigure(0, weight=1)
        browse_row.grid_columnconfigure(1, weight=1)

        self.browse_mt5_button = self._create_button(browse_row, self._t("mt5.browse_button"), self._browse_mt5_terminal, primary=False)
        self.browse_mt5_button.grid(row=0, column=0, sticky="ew", padx=(0, 8))

        self.launch_mt5_button = self._create_button(browse_row, self._t("mt5.launch_button"), self._handle_launch_mt5, primary=True)
        self.launch_mt5_button.grid(row=0, column=1, sticky="ew")

        self.mt5_status_box = tk.Frame(
            card,
            bg=self.PANEL_BG,
            highlightbackground="#2A241C",
            highlightthickness=1,
            padx=14,
            pady=12,
        )
        self.mt5_status_box.pack(fill="x", pady=(12, 8))

        self.mt5_status_label = tk.Label(
            self.mt5_status_box,
            textvariable=self.status_var,
            bg=self.PANEL_BG,
            fg=self.TEXT_SECONDARY,
            font=("Segoe UI", 10),
            justify="left",
            wraplength=500,
        )
        self.mt5_status_label.pack(anchor="w")

        footer_line = tk.Frame(card, bg="#30291E", height=1)
        footer_line.pack(fill="x", pady=(18, 12))

        footer_label = tk.Label(
            card,
            text=self._t("mt5.footer"),
            bg=self.CARD_BG,
            fg=self.TEXT_MUTED,
            font=("Segoe UI", 9),
            justify="center",
        )
        footer_label.pack()

        self._mount_card(card)
        self.mt5_path_entry.focus_set()

    def _create_field(
        self,
        parent: tk.Frame,
        label: str,
        variable: tk.StringVar,
        show: Optional[str] = None,
    ) -> dict[str, tk.Widget]:
        wrapper = tk.Frame(
            parent,
            bg=self.INPUT_BG,
            highlightbackground=self.INPUT_BORDER,
            highlightthickness=1,
            padx=14,
            pady=9,
        )
        title = tk.Label(
            wrapper,
            text=label,
            bg=self.INPUT_BG,
            fg=self.TEXT_MUTED,
            font=("Segoe UI", 9),
            anchor="w",
        )
        title.pack(fill="x", anchor="w")
        entry = tk.Entry(
            wrapper,
            textvariable=variable,
            show=show,
            bd=0,
            relief="flat",
            bg=self.INPUT_BG,
            fg="#F3EEE4",
            insertbackground=self.TEXT_PRIMARY,
            font=("Segoe UI", 12),
        )
        entry.pack(fill="x", pady=(5, 0))
        return {"frame": wrapper, "entry": entry}

    def _create_button(self, parent: tk.Frame, text: str, command: Callable[[], None], primary: bool) -> tk.Button:
        button = tk.Button(
            parent,
            text=text,
            command=command,
            bd=0,
            relief="flat",
            cursor="hand2",
            padx=18,
            pady=13,
            font=("Segoe UI Semibold", 11),
        )
        if primary:
            button.configure(
                bg=self.PRIMARY_BUTTON_BG,
                activebackground=self.PRIMARY_BUTTON_ACTIVE,
                fg=self.PRIMARY_BUTTON_TEXT,
                activeforeground=self.PRIMARY_BUTTON_TEXT,
            )
        else:
            button.configure(
                bg=self.SECONDARY_BUTTON_BG,
                activebackground=self.SECONDARY_BUTTON_ACTIVE,
                fg=self.SECONDARY_BUTTON_TEXT,
                activeforeground=self.SECONDARY_BUTTON_TEXT,
                highlightbackground=self.CARD_BORDER,
                highlightthickness=1,
            )
        return button

    def _load_logo(self) -> None:
        logo = self.logo_image.copy()
        logo.thumbnail((176, 176))
        self.logo_photo = ImageTk.PhotoImage(logo)

    def _apply_window_icon(self) -> None:
        icon_path = self.settings.app_icon_path
        if icon_path is None:
            return
        if icon_path.suffix.lower() == ".ico":
            try:
                self.root.iconbitmap(str(icon_path))
                return
            except tk.TclError:
                pass
        if self.logo_photo is not None:
            try:
                self.root.iconphoto(True, self.logo_photo)
            except tk.TclError:
                pass

    def _refresh_background(self, _event=None) -> None:
        width = max(self.root.winfo_width(), 980)
        height = max(self.root.winfo_height(), 680)
        if self._bg_size == (width, height) and self.background_photo is not None:
            self._position_card()
            return

        self._bg_size = (width, height)
        background = self.background_image.resize((width, height), Image.LANCZOS)
        self.background_photo = ImageTk.PhotoImage(background)

        if self.background_item is None:
            self.background_item = self.canvas.create_image(0, 0, image=self.background_photo, anchor="nw")
        else:
            self.canvas.itemconfigure(self.background_item, image=self.background_photo)

        if self.overlay_item is None:
            self.overlay_item = self.canvas.create_rectangle(0, 0, width, height, fill="#050505", outline="")
            self.canvas.itemconfigure(self.overlay_item, stipple="gray50")
        else:
            self.canvas.coords(self.overlay_item, 0, 0, width, height)

        self.canvas.tag_raise(self.background_item)
        self.canvas.tag_raise(self.overlay_item)
        if self.card_window is not None:
            self.canvas.tag_raise(self.card_window)
        self._position_card()
        self.canvas.config(width=width, height=height)

    def _handle_send_code(self) -> None:
        self.account_var.set("")
        self.status_var.set(self._t("login.send_status"))
        self._set_busy(True)
        self._run_in_background(
            lambda: self.telegram_service.start_login(self.phone_var.get()),
            self._after_send_code,
        )

    def _after_send_code(self, result: AuthResult) -> None:
        self._set_busy(False)
        if result.status == "authenticated" and result.user is not None:
            self._sync_user_to_sheet(result.user, result.message)
            return

        self.code_var.set("")
        self.password_var.set("")
        self.status_var.set(result.message)
        self._set_step("code")
        self.code_field["entry"].focus_set()

    def _after_restore_session(self, result: AuthResult) -> None:
        self._set_busy(False)
        if result.status == "restored" and result.user is not None:
            self.current_user = result.user
            self._save_app_state(telegram_phone=result.user.phone or self.phone_var.get().strip())
            self._sync_user_to_sheet(result.user, result.message)
            return

        self.status_var.set(result.message)
        self._set_step("phone")
        self.phone_field["entry"].focus_set()

    def _handle_verify_code(self) -> None:
        self.status_var.set(self._t("login.verify_code_status"))
        self._set_busy(True)
        self._run_in_background(lambda: self.telegram_service.verify_code(self.code_var.get()), self._after_verify_code)

    def _after_verify_code(self, result: AuthResult) -> None:
        self._set_busy(False)
        if result.status == "password_required":
            self.status_var.set(result.message)
            self._set_step("password")
            self.password_field["entry"].focus_set()
            return

        if result.user is not None:
            self._sync_user_to_sheet(result.user, result.message)

    def _handle_verify_password(self) -> None:
        self.status_var.set(self._t("login.verify_password_status"))
        self._set_busy(True)
        self._run_in_background(lambda: self.telegram_service.verify_password(self.password_var.get()), self._after_verify_password)

    def _after_verify_password(self, result: AuthResult) -> None:
        self._set_busy(False)
        if result.user is not None:
            self._sync_user_to_sheet(result.user, result.message)

    def _sync_user_to_sheet(self, user: AuthenticatedUser, login_message: str) -> None:
        self.status_var.set(self._t("login.sync_status"))
        self._set_busy(True)
        self.current_user = user

        def task() -> tuple[AuthenticatedUser, str, LicenseInfo]:
            warning = ""
            try:
                self.sheets_service.append_account(user)
            except GoogleSheetsError as exc:
                warning = self._t("sheets.sync_warning", error=exc)
            license_info = self.sheets_service.get_license_info(str(user.account_id))
            return user, warning, license_info

        self._run_in_background(
            task,
            lambda result: self._after_sync_user(
                user=result[0],
                login_message=login_message,
                warning=result[1],
                license_info=result[2],
            ),
        )

    def _after_sync_user(self, user: AuthenticatedUser, login_message: str, warning: str, license_info: LicenseInfo) -> None:
        self._set_busy(False)
        self.current_license = license_info
        status_message = " ".join(
            part.strip()
            for part in [login_message, warning, license_info.message]
            if part and part.strip()
        )
        self.status_var.set(status_message)
        self.account_var.set(self._format_current_user(prefix=self._t("common.account_logged_in")))
        self._save_app_state(telegram_phone=user.phone or self.phone_var.get().strip())

        if not license_info.is_valid:
            if self.current_screen == "flash":
                self._show_login_screen()
                self.status_var.set(status_message)
                self.account_var.set(self._format_current_user(prefix=self._t("common.account_logged_in")))
            self._set_step("done")
            return

        self._continue_to_dashboard_or_mt5_setup()

    def _continue_to_dashboard_or_mt5_setup(self) -> None:
        if self.current_user is None:
            self._return_to_login_for_authentication()
            return
        if self._is_admin_license():
            accounts = self.mt5_account_service.list_accounts()
            saved_mt5_path = self.app_state.mt5_terminal_path.strip()
            if not accounts and not saved_mt5_path:
                self._show_mt5_setup_screen()
                return
            if not accounts and saved_mt5_path:
                try:
                    self.mt5_launcher.validate_terminal_path(saved_mt5_path)
                except MT5LauncherError as exc:
                    self._show_mt5_setup_screen(str(exc))
                    return
            self.status_var.set(self._t("mt5.launch_status"))
            self._set_busy(True)
            self._run_in_background(self._launch_all_admin_mt5_accounts, self._after_launch_admin_mt5)
            return

        saved_mt5_path = self.app_state.mt5_terminal_path.strip()
        if not saved_mt5_path:
            self._show_mt5_setup_screen()
            return

        try:
            validated_path = self.mt5_launcher.validate_terminal_path(saved_mt5_path)
        except MT5LauncherError:
            self._show_mt5_setup_screen(self._t("mt5.invalid_saved_path"))
            return

        self.mt5_path_var.set(str(validated_path))
        self.status_var.set(self._t("mt5.restore_and_open"))
        self._set_busy(True)
        self._run_in_background(lambda: self.mt5_launcher.launch_minimized(str(validated_path)), self._after_launch_mt5)

    def _browse_mt5_terminal(self) -> None:
        selected_path = filedialog.askopenfilename(
            parent=self.root,
            title=self._t("mt5.file_dialog_title"),
            filetypes=[
                (self._t("mt5.filetype_terminal"), "terminal.exe terminal64.exe"),
                (self._t("mt5.filetype_executable"), "*.exe"),
                (self._t("mt5.filetype_all"), "*.*"),
            ],
        )
        if selected_path:
            self.mt5_path_var.set(selected_path)
            self.status_var.set(self._t("mt5.path_selected"))

    def _handle_launch_mt5(self) -> None:
        if self.current_user is None:
            self._return_to_login_for_authentication()
            return

        selected_path = self.mt5_path_var.get().strip()
        if not selected_path:
            self.status_var.set(self._t("mt5.choose_terminal"))
            return

        try:
            self.mt5_launcher.validate_terminal_path(selected_path)
        except MT5LauncherError as exc:
            self.status_var.set(str(exc))
            return

        self.status_var.set(self._t("mt5.launch_status"))
        self._set_busy(True)
        self._run_in_background(self._launch_selected_mt5_account, self._after_launch_mt5_with_account)

    def _launch_all_admin_mt5_accounts(self) -> tuple[list[Path], str, str]:
        accounts = self.mt5_account_service.list_accounts()
        if not accounts:
            legacy_path = self.mt5_path_var.get().strip() or self.app_state.mt5_terminal_path.strip()
            if not legacy_path:
                raise MT5LauncherError(self._t("mt5.choose_terminal"))
            validated_path = self.mt5_launcher.validate_terminal_path(legacy_path)
            seeded = self.mt5_account_service.ensure_legacy_account(
                str(validated_path),
                preferred_name=Path(validated_path).parent.name or Path(validated_path).stem or "MT5",
                default_lot=self.app_state.mt5_default_lot if self.app_state.mt5_default_lot > 0 else self.settings.mt5_default_lot,
                set_active=True,
            )
            accounts = [seeded] if seeded is not None else []

        launched_paths: list[Path] = []
        errors: list[str] = []
        selected_account_key = ""

        for account in accounts:
            if account is None:
                continue
            if not selected_account_key:
                selected_account_key = account.account_key
            try:
                launched_paths.append(self.mt5_launcher.launch_minimized(account.terminal_path))
            except MT5LauncherError as exc:
                errors.append(f"{account.display_name}: {exc}")

        return launched_paths, selected_account_key, "\n".join(errors)

    def _after_launch_admin_mt5(self, result: tuple[list[Path], str, str]) -> None:
        self._set_busy(False)
        if self.current_user is None:
            self._return_to_login_for_authentication()
            return
        launched_paths, account_key, errors = result
        if not launched_paths:
            message = errors or self._t("mt5.choose_terminal")
            self._show_mt5_setup_screen(message)
            return

        selected_path = str(launched_paths[0])
        if selected_path:
            self._save_app_state(mt5_terminal_path=selected_path, selected_mt5_account_key=account_key)
        self.mt5_path_var.set(selected_path)
        self.dashboard_context = {
            "telegram_id": str(self.current_user.account_id if self.current_user else ""),
            "telegram_phone": self.current_user.phone if self.current_user else self.phone_var.get().strip(),
            "telegram_username": self.current_user.username if self.current_user else "",
            "telegram_name": (
                " ".join(
                    part
                    for part in [
                        self.current_user.first_name if self.current_user else "",
                        self.current_user.last_name if self.current_user else "",
                    ]
                    if part
                ).strip()
                or "Ton Ngo Khong"
            ),
            "mt5_terminal_path": selected_path,
            "license_expires_at": self.current_license.expires_at if self.current_license else "",
            "license_status": self.current_license.status if self.current_license else "",
            "license_role": self.current_license.role if self.current_license else "user",
            "license_note": self.current_license.note if self.current_license else "",
            "license_message": self.current_license.message if self.current_license else "",
            "license_days_remaining": (
                str(self.current_license.days_remaining)
                if self.current_license and self.current_license.days_remaining is not None
                else ""
            ),
            "selected_mt5_account_key": account_key,
            "language": self.current_language,
        }
        if errors:
            self.status_var.set(errors)
        self.root.after(0, self._close_and_continue)

    def _after_launch_mt5(self, mt5_path: Path, account_key: str = "") -> None:
        self._set_busy(False)
        if self.current_user is None:
            self._return_to_login_for_authentication()
            return
        self._save_app_state(mt5_terminal_path=str(mt5_path), selected_mt5_account_key=account_key)
        self.mt5_path_var.set(str(mt5_path))
        self.dashboard_context = {
            "telegram_id": str(self.current_user.account_id if self.current_user else ""),
            "telegram_phone": self.current_user.phone if self.current_user else self.phone_var.get().strip(),
            "telegram_username": self.current_user.username if self.current_user else "",
            "telegram_name": (
                " ".join(
                    part
                    for part in [
                        self.current_user.first_name if self.current_user else "",
                        self.current_user.last_name if self.current_user else "",
                    ]
                    if part
                ).strip()
                or "Ton Ngo Khong"
            ),
            "mt5_terminal_path": str(mt5_path),
            "license_expires_at": self.current_license.expires_at if self.current_license else "",
            "license_status": self.current_license.status if self.current_license else "",
            "license_role": self.current_license.role if self.current_license else "user",
            "license_note": self.current_license.note if self.current_license else "",
            "license_message": self.current_license.message if self.current_license else "",
            "license_days_remaining": (
                str(self.current_license.days_remaining)
                if self.current_license and self.current_license.days_remaining is not None
                else ""
            ),
            "selected_mt5_account_key": account_key,
            "language": self.current_language,
        }
        self.root.after(0, self._close_and_continue)

    def _after_launch_mt5_with_account(self, result: tuple[Path, str]) -> None:
        mt5_path, account_key = result
        self._after_launch_mt5(mt5_path, account_key=account_key)

    def _reset_form(self) -> None:
        self.executor.submit(self.telegram_service.close)
        self.phone_var.set("")
        self.code_var.set("")
        self.password_var.set("")
        self.status_var.set(self._t("login.initial_status"))
        self.account_var.set("")
        self.current_user = None
        self.current_license = None
        self.current_step = "phone"
        self.root.title(self._t("app.title_login"))
        self._show_login_screen()

    def _return_to_login_for_authentication(self) -> None:
        self.dashboard_context = None
        self.current_user = None
        self.current_license = None
        self.current_step = "phone"
        self._show_login_screen()
        self.status_var.set(self._t("login.authentication_required"))
        self._set_step("phone")

    def _logout_current_account(self) -> None:
        self._save_app_state(telegram_phone="")
        self._reset_form()

    def _set_step(self, step: str) -> None:
        self.current_step = step
        self.code_field["frame"].pack_forget()
        self.password_field["frame"].pack_forget()
        self.send_button.grid_remove()
        self.verify_button.grid_remove()
        self.password_button.grid_remove()

        if step == "phone":
            self.step_var.set(self._t("login.step_phone"))
            self.helper_var.set(self._t("login.helper_phone"))
            self.send_button.grid()
            self.phone_field["entry"].configure(state="normal")
            self.code_field["entry"].configure(state="disabled")
            self.password_field["entry"].configure(state="disabled")
            self.phone_field["entry"].focus_set()
        elif step == "code":
            self.step_var.set(self._t("login.step_code"))
            self.helper_var.set(self._t("login.helper_code"))
            self.code_field["frame"].pack(fill="x", pady=(0, 12))
            self.verify_button.grid()
            self.phone_field["entry"].configure(state="disabled")
            self.code_field["entry"].configure(state="normal")
            self.password_field["entry"].configure(state="disabled")
        elif step == "password":
            self.step_var.set(self._t("login.step_password"))
            self.helper_var.set(self._t("login.helper_password"))
            self.code_field["frame"].pack(fill="x", pady=(0, 12))
            self.password_field["frame"].pack(fill="x", pady=(0, 8))
            self.password_button.grid()
            self.phone_field["entry"].configure(state="disabled")
            self.code_field["entry"].configure(state="disabled")
            self.password_field["entry"].configure(state="normal")
        else:
            self.step_var.set(self._t("login.step_done"))
            self.helper_var.set(self._t("login.helper_done"))
            self.phone_field["entry"].configure(state="disabled")
            self.code_field["entry"].configure(state="disabled")
            self.password_field["entry"].configure(state="disabled")

    def _set_busy(self, busy: bool) -> None:
        state = "disabled" if busy else "normal"
        cursor = "watch" if busy else "hand2"

        for widget_name in (
            "send_button",
            "verify_button",
            "password_button",
            "reset_button",
            "browse_mt5_button",
            "launch_mt5_button",
        ):
            widget = getattr(self, widget_name, None)
            if widget is not None and widget.winfo_exists():
                widget.configure(state=state, cursor=cursor)

    def _run_in_background(self, task: Callable[[], object], on_success: Callable[[object], None]) -> None:
        future = self.executor.submit(task)
        future.add_done_callback(lambda completed: self.root.after(0, lambda: self._resolve_future(completed, on_success)))

    def _resolve_future(self, future: Future, on_success: Callable[[object], None]) -> None:
        try:
            result = future.result()
        except TelegramAuthError as exc:
            self._set_busy(False)
            self.status_var.set(str(exc))
            return
        except GoogleSheetsError as exc:
            self._set_busy(False)
            self.status_var.set(str(exc))
            return
        except MT5LauncherError as exc:
            self._set_busy(False)
            if self.current_user is not None and self.current_license and self.current_license.is_valid:
                self._show_mt5_setup_screen(str(exc))
            else:
                self.status_var.set(str(exc))
            return
        except Exception as exc:
            self._set_busy(False)
            self.status_var.set(self._t("login.status_unexpected", error=exc))
            return

        on_success(result)

    def _format_current_user(self, prefix: Optional[str] = None) -> str:
        prefix = prefix or self._t("common.account_prefix")
        if self.current_user is None:
            return f"{prefix}:\n{self._t('common.no_data')}"

        return (
            f"{prefix}:\n"
            f"{self._t('common.label_id'):<10}: {self.current_user.account_id}\n"
            f"{self._t('common.label_phone'):<10}: {self.current_user.phone or self.phone_var.get().strip()}\n"
            f"{self._t('common.label_username'):<10}: {self.current_user.username or self._t('common.unknown')}"
        )

    def _save_app_state(
        self,
        telegram_phone: Optional[str] = None,
        mt5_terminal_path: Optional[str] = None,
        selected_mt5_account_key: Optional[str] = None,
        language: Optional[str] = None,
    ) -> None:
        self.app_state = AppState(
            telegram_phone=self.app_state.telegram_phone if telegram_phone is None else telegram_phone,
            mt5_terminal_path=self.app_state.mt5_terminal_path if mt5_terminal_path is None else mt5_terminal_path,
            mt5_default_lot=self.app_state.mt5_default_lot,
            selected_mt5_account_key=(
                self.app_state.selected_mt5_account_key
                if selected_mt5_account_key is None
                else selected_mt5_account_key
            ),
            language=self.app_state.language if language is None else language,
        )
        self.app_state_service.save(self.app_state)

    def _launch_selected_mt5_account(self) -> tuple[Path, str]:
        launched_path = self.mt5_launcher.launch_minimized(self.mt5_path_var.get())
        self._save_app_state(mt5_terminal_path=str(launched_path))
        account = self._seed_mt5_account(str(launched_path), set_active=True) if self._is_admin_license() else None
        account_key = account.account_key if account is not None else ""
        return launched_path, account_key

    def _is_admin_license(self) -> bool:
        return bool(self.current_license and (self.current_license.role or "").strip().lower() == "admin")

    def _resolve_active_mt5_account(self) -> MT5AccountConfig | None:
        selected_key = self.app_state.selected_mt5_account_key.strip()
        if selected_key:
            selected = self.mt5_account_service.get_account(selected_key)
            if selected is not None:
                return selected

        active_account = self.mt5_account_service.get_active_account()
        if active_account is not None:
            self._save_app_state(
                selected_mt5_account_key=active_account.account_key,
            )
            return active_account

        legacy_path = self.app_state.mt5_terminal_path.strip()
        if not legacy_path:
            return None

        return self._seed_mt5_account(legacy_path, set_active=True)

    def _seed_mt5_account(self, terminal_path: str, set_active: bool) -> MT5AccountConfig | None:
        normalized_path = str(terminal_path or "").strip()
        if not normalized_path:
            return None

        preferred_name = Path(normalized_path).parent.name or Path(normalized_path).stem or "MT5"
        account = self.mt5_account_service.ensure_legacy_account(
            normalized_path,
            preferred_name=preferred_name,
            default_lot=self.app_state.mt5_default_lot if self.app_state.mt5_default_lot > 0 else self.settings.mt5_default_lot,
            set_active=set_active,
        )
        if account is not None:
            self._save_app_state(
                selected_mt5_account_key=account.account_key,
            )
        return account

    def _on_close(self) -> None:
        self._shutdown_async_resources()
        self.root.destroy()

    def _close_and_continue(self) -> None:
        self._shutdown_async_resources()
        self.root.quit()
        self.root.destroy()

    def _shutdown_async_resources(self) -> None:
        try:
            future = self.executor.submit(self.telegram_service.shutdown)
            future.result(timeout=15)
        except RuntimeError:
            pass
        except Exception:
            pass
        finally:
            self.executor.shutdown(wait=True, cancel_futures=False)
