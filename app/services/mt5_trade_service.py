from __future__ import annotations

import calendar
import math
from collections import defaultdict
from contextlib import contextmanager
from dataclasses import replace
from datetime import date, datetime
from pathlib import Path
from time import perf_counter
from typing import Optional

from app.config.settings import AppSettings
from app.i18n import tr
from app.services.comment_alias_service import CommentAliasService
from app.services.signal_models import AccountSnapshot, DailyProfitSnapshot, ParsedSignal, PositionSnapshot, RuntimeLogEvent, TradeExecutionResult
from app.services.symbol_mapping_service import SymbolMappingService


class MT5TradeServiceError(Exception):
    """Raised when trading actions cannot be completed in MT5."""


class MT5TradeService:
    CANONICAL_SYMBOL_ALIASES = {
        "XAUUSD": {"XAUUSD", "GOLD"},
        "XAGUSD": {"XAGUSD", "SILVER"},
    }

    def __init__(self, settings: AppSettings) -> None:
        self.settings = settings
        self.symbol_mapping_service = SymbolMappingService(settings.symbol_mapping_db_path)
        self.comment_alias_service = CommentAliasService(settings.comment_alias_db_path)

    def process_signal(
        self,
        terminal_path: str,
        signal: ParsedSignal,
        mapping_scope: str = SymbolMappingService.USER_SCOPE,
        default_lot: float | None = None,
    ) -> TradeExecutionResult:
        logs: list[RuntimeLogEvent] = []
        success = False
        status_code = "failed"
        mt5_comment = self._resolve_mt5_comment(signal.comment)

        with self._connected(terminal_path) as mt5:
            self._ensure_trading_enabled(mt5)
            resolved_symbol = self._resolve_symbol(mt5, signal.symbol, mapping_scope)
            signal = replace(signal, symbol=resolved_symbol)
            trade_lot = self._normalize_lot(default_lot if default_lot is not None else self.settings.mt5_default_lot)

            if signal.action == "open":
                opened = self._open_signal(mt5, signal, mt5_comment, trade_lot, logs)
                success = opened
                status_code = "opened" if opened else "ignored"
            elif signal.action == "update":
                updated_any = self._update_signal(mt5, signal, mt5_comment, logs)
                success = updated_any
                status_code = "updated" if updated_any else "ignored"
            elif signal.action == "close":
                closed_any = self._close_signal(mt5, signal, mt5_comment, logs)
                success = closed_any
                status_code = "closed" if closed_any else "ignored"
            elif signal.action == "partial_close":
                closed_any = self._partial_close_signal(mt5, signal, mt5_comment, logs)
                success = closed_any
                status_code = "partial_closed" if closed_any else "ignored"
            else:
                raise MT5TradeServiceError(tr("signal.unsupported_action", action=signal.action))

            positions = self._get_positions(mt5)
            account = self._get_account_snapshot(mt5)

        if not logs:
            logs.append(self._log("info", tr("signal.mt5_no_changes", comment=signal.comment)))

        return TradeExecutionResult(
            signal=signal,
            success=success,
            status_code=status_code,
            logs=logs,
            positions=positions,
            account=account,
        )

    def fetch_terminal_state(self, terminal_path: str) -> tuple[Optional[AccountSnapshot], list[PositionSnapshot], list[RuntimeLogEvent], int | None]:
        logs: list[RuntimeLogEvent] = []
        with self._connected(terminal_path) as mt5:
            ping_started = perf_counter()
            account = self._get_account_snapshot(mt5)
            ping_ms = max(1, int((perf_counter() - ping_started) * 1000))
            positions = self._get_positions(mt5)
            if account is None:
                logs.append(self._log("warning", tr("signal.mt5_no_account")))
            return account, positions, logs, ping_ms

    def fetch_daily_profit_history(self, terminal_path: str, year: int, month: int) -> list[DailyProfitSnapshot]:
        with self._connected(terminal_path) as mt5:
            start_time = datetime(year, month, 1)
            last_day = calendar.monthrange(year, month)[1]
            end_time = datetime(year, month, last_day, 23, 59, 59)
            deals = mt5.history_deals_get(start_time, end_time) or []

            daily_stats: dict[date, dict[str, float | int]] = defaultdict(
                lambda: {"profit": 0.0, "deals_count": 0, "wins": 0, "losses": 0}
            )

            for deal in deals:
                symbol = str(getattr(deal, "symbol", "") or "").strip()
                if not symbol:
                    continue

                deal_day = datetime.fromtimestamp(int(getattr(deal, "time", 0))).date()
                profit = float(getattr(deal, "profit", 0.0))
                commission = float(getattr(deal, "commission", 0.0))
                swap = float(getattr(deal, "swap", 0.0))
                fee = float(getattr(deal, "fee", 0.0))
                total = profit + commission + swap + fee

                stat = daily_stats[deal_day]
                stat["profit"] = float(stat["profit"]) + total
                stat["deals_count"] = int(stat["deals_count"]) + 1
                if total >= 0:
                    stat["wins"] = int(stat["wins"]) + 1
                else:
                    stat["losses"] = int(stat["losses"]) + 1

            snapshots = [
                DailyProfitSnapshot(
                    day=day,
                    profit=float(values["profit"]),
                    deals_count=int(values["deals_count"]),
                    wins=int(values["wins"]),
                    losses=int(values["losses"]),
                )
                for day, values in sorted(daily_stats.items(), key=lambda item: item[0])
            ]
            return snapshots

    @contextmanager
    def _connected(self, terminal_path: str):
        candidate = Path(terminal_path).expanduser()
        try:
            import MetaTrader5 as mt5
        except ImportError as exc:
            raise MT5TradeServiceError(tr("signal.mt5_missing_package")) from exc

        if not mt5.initialize(path=str(candidate)):
            error_code, error_message = mt5.last_error()
            raise MT5TradeServiceError(tr("signal.mt5_initialize_failed", error=f"{error_code}: {error_message}"))

        try:
            yield mt5
        finally:
            mt5.shutdown()

    def _ensure_trading_enabled(self, mt5) -> None:
        terminal_info = mt5.terminal_info()
        if terminal_info is None:
            raise MT5TradeServiceError(tr("signal.mt5_terminal_info_missing"))
        if not getattr(terminal_info, "trade_allowed", False):
            raise MT5TradeServiceError(tr("signal.mt5_trade_disabled"))

    def _resolve_symbol(self, mt5, requested_symbol: str, mapping_scope: str) -> str:
        requested_canonical = self._canonical_symbol(requested_symbol)
        mapped_symbol = self.symbol_mapping_service.resolve_target(
            mapping_scope,
            requested_symbol,
            requested_canonical,
        )
        if mapped_symbol and mt5.symbol_select(mapped_symbol, True):
            return mapped_symbol

        if mt5.symbol_select(requested_symbol, True):
            return requested_symbol

        requested_lower = requested_symbol.lower()
        symbols = mt5.symbols_get() or []

        for symbol_info in symbols:
            name = getattr(symbol_info, "name", "")
            if name.lower() == requested_lower:
                mt5.symbol_select(name, True)
                return name

        for symbol_info in symbols:
            name = getattr(symbol_info, "name", "")
            if name.lower().startswith(requested_lower) or requested_lower.startswith(name.lower()):
                mt5.symbol_select(name, True)
                return name

        normalized_requested = "".join(char for char in requested_lower if char.isalnum())
        for symbol_info in symbols:
            name = getattr(symbol_info, "name", "")
            normalized_name = "".join(char for char in name.lower() if char.isalnum())
            if normalized_name == normalized_requested:
                mt5.symbol_select(name, True)
                return name

        canonical_matches: list[str] = []
        for symbol_info in symbols:
            name = getattr(symbol_info, "name", "")
            if self._canonical_symbol(name) == requested_canonical:
                canonical_matches.append(name)

        if canonical_matches:
            # Prefer the shortest broker symbol when multiple variants share the same canonical form.
            best_match = sorted(canonical_matches, key=len)[0]
            mt5.symbol_select(best_match, True)
            return best_match

        raise MT5TradeServiceError(tr("signal.mt5_symbol_unavailable", symbol=requested_symbol))

    @classmethod
    def _canonical_symbol(cls, symbol: str) -> str:
        cleaned = cls._clean_symbol(symbol)
        for canonical, aliases in cls.CANONICAL_SYMBOL_ALIASES.items():
            for alias in sorted(aliases, key=len, reverse=True):
                if cleaned == alias or cleaned.startswith(alias) or cleaned.endswith(alias):
                    return canonical
        return cleaned

    @staticmethod
    def _clean_symbol(symbol: str) -> str:
        return "".join(char for char in (symbol or "").upper().strip() if char.isalnum())

    def _resolve_mt5_comment(self, original_comment: str) -> str:
        alias = self.comment_alias_service.get_or_create_alias(original_comment)
        return alias.mt5_comment

    def _open_signal(
        self,
        mt5,
        signal: ParsedSignal,
        mt5_comment: str,
        default_lot: float,
        logs: list[RuntimeLogEvent],
    ) -> bool:
        matching_positions = [
            position
            for position in (mt5.positions_get() or [])
            if self._comment_matches(getattr(position, "comment", ""), signal.comment, mt5_comment)
        ]
        matching_orders = [
            order
            for order in (mt5.orders_get() or [])
            if self._comment_matches(getattr(order, "comment", ""), signal.comment, mt5_comment)
        ]
        if matching_positions or matching_orders:
            logs.append(
                self._log(
                    "warning",
                    tr(
                        "signal.mt5_duplicate_comment",
                        comment=signal.comment,
                        positions=len(matching_positions),
                        orders=len(matching_orders),
                    ),
                )
            )
            return False

        tick = mt5.symbol_info_tick(signal.symbol)
        if tick is None:
            raise MT5TradeServiceError(tr("signal.mt5_tick_unavailable", symbol=signal.symbol))

        symbol_info = mt5.symbol_info(signal.symbol)
        if symbol_info is None:
            raise MT5TradeServiceError(tr("signal.mt5_symbol_unavailable", symbol=signal.symbol))

        request = {
            "symbol": signal.symbol,
            "volume": default_lot,
            "sl": signal.sl or 0.0,
            "tp": signal.tp or 0.0,
            "comment": mt5_comment,
            "magic": self.settings.mt5_magic_number,
            "deviation": self.settings.mt5_deviation,
            "type_time": mt5.ORDER_TIME_GTC,
        }

        if signal.order_kind == "limit":
            request.update(
                {
                    "action": mt5.TRADE_ACTION_PENDING,
                    "type": mt5.ORDER_TYPE_BUY_LIMIT if signal.order_side == "buy" else mt5.ORDER_TYPE_SELL_LIMIT,
                    "price": signal.price,
                }
            )
        else:
            request.update(
                {
                    "action": mt5.TRADE_ACTION_DEAL,
                    "type": mt5.ORDER_TYPE_BUY if signal.order_side == "buy" else mt5.ORDER_TYPE_SELL,
                    "price": tick.ask if signal.order_side == "buy" else tick.bid,
                }
            )

        result = self._send_trade_request(mt5, request, symbol_info)
        self._ensure_trade_success(mt5, result)
        logs.append(
            self._log(
                "success",
                tr(
                    "signal.mt5_opened",
                    symbol=signal.symbol,
                    side=signal.order_side.upper(),
                    comment=signal.comment,
                ),
            )
        )
        return True

    def _update_signal(self, mt5, signal: ParsedSignal, mt5_comment: str, logs: list[RuntimeLogEvent]) -> bool:
        updated_any = False
        orders = [
            order for order in (mt5.orders_get() or [])
            if self._comment_matches(getattr(order, "comment", ""), signal.comment, mt5_comment)
        ]
        for order in orders:
            request = {
                "action": mt5.TRADE_ACTION_MODIFY,
                "order": order.ticket,
                "price": signal.price if signal.price is not None else order.price_open,
                "sl": signal.sl if signal.sl is not None else order.sl,
                "tp": signal.tp if signal.tp is not None else order.tp,
            }
            result = mt5.order_send(request)
            self._ensure_trade_success(mt5, result)
            logs.append(self._log("success", tr("signal.mt5_order_updated", ticket=order.ticket, comment=signal.comment)))
            updated_any = True

        positions = [
            position for position in (mt5.positions_get() or [])
            if self._comment_matches(getattr(position, "comment", ""), signal.comment, mt5_comment)
        ]
        for position in positions:
            request = {
                "action": mt5.TRADE_ACTION_SLTP,
                "position": position.ticket,
                "symbol": position.symbol,
                "sl": signal.sl if signal.sl is not None else position.sl,
                "tp": signal.tp if signal.tp is not None else position.tp,
            }
            result = mt5.order_send(request)
            self._ensure_trade_success(mt5, result)
            logs.append(self._log("success", tr("signal.mt5_position_updated", ticket=position.ticket, comment=signal.comment)))
            updated_any = True

        if not updated_any:
            logs.append(self._log("warning", tr("signal.mt5_no_match", comment=signal.comment)))
        return updated_any

    def _close_signal(self, mt5, signal: ParsedSignal, mt5_comment: str, logs: list[RuntimeLogEvent]) -> bool:
        closed_any = False
        orders = [
            order for order in (mt5.orders_get() or [])
            if self._comment_matches(getattr(order, "comment", ""), signal.comment, mt5_comment)
        ]
        for order in orders:
            result = mt5.order_send({"action": mt5.TRADE_ACTION_REMOVE, "order": order.ticket})
            self._ensure_trade_success(mt5, result)
            logs.append(self._log("success", tr("signal.mt5_order_removed", ticket=order.ticket, comment=signal.comment)))
            closed_any = True

        tick_cache: dict[str, object] = {}
        positions = [
            position for position in (mt5.positions_get() or [])
            if self._comment_matches(getattr(position, "comment", ""), signal.comment, mt5_comment)
        ]
        for position in positions:
            self._send_position_close(mt5, position, float(position.volume), mt5_comment, tick_cache)
            logs.append(self._log("success", tr("signal.mt5_position_closed", ticket=position.ticket, comment=signal.comment)))
            closed_any = True

        if not closed_any:
            logs.append(self._log("warning", tr("signal.mt5_no_match", comment=signal.comment)))
        return closed_any

    def _partial_close_signal(
        self,
        mt5,
        signal: ParsedSignal,
        mt5_comment: str,
        logs: list[RuntimeLogEvent],
    ) -> bool:
        if signal.closed_volume is None or signal.remaining_volume is None:
            raise MT5TradeServiceError(tr("signal.mt5_partial_volume_missing"))

        matching_positions = [
            position
            for position in (mt5.positions_get() or [])
            if self._comment_matches(getattr(position, "comment", ""), signal.comment, mt5_comment)
            and str(getattr(position, "symbol", "")).lower() == signal.symbol.lower()
            and (
                (signal.order_side == "buy" and position.type == mt5.POSITION_TYPE_BUY)
                or (signal.order_side == "sell" and position.type == mt5.POSITION_TYPE_SELL)
            )
        ]
        if not matching_positions:
            logs.append(self._log("warning", tr("signal.mt5_no_match", comment=signal.comment)))
            return False
        if len(matching_positions) > 1:
            raise MT5TradeServiceError(
                tr("signal.mt5_partial_multiple_matches", count=len(matching_positions), comment=signal.comment)
            )

        source_total_volume = float(signal.closed_volume) + float(signal.remaining_volume)
        if source_total_volume <= 0:
            raise MT5TradeServiceError(tr("signal.mt5_partial_invalid_ratio"))
        close_ratio = float(signal.closed_volume) / source_total_volume
        position = matching_positions[0]
        close_volume = self._calculate_partial_close_volume(mt5, position, close_ratio)
        if close_volume is None:
            logs.append(
                self._log(
                    "warning",
                    tr(
                        "signal.mt5_partial_too_small",
                        percent=self._format_percent(close_ratio),
                        current=self._format_volume(float(position.volume)),
                        comment=signal.comment,
                    ),
                )
            )
            return False

        tick_cache: dict[str, object] = {}
        self._send_position_close(mt5, position, close_volume, mt5_comment, tick_cache)
        logs.append(
            self._log(
                "success",
                tr(
                    "signal.mt5_position_partial_closed",
                    ticket=position.ticket,
                    percent=self._format_percent(close_ratio),
                    volume=self._format_volume(close_volume),
                    remaining=self._format_volume(float(position.volume) - close_volume),
                    comment=signal.comment,
                ),
            )
        )
        return True

    def _send_position_close(
        self,
        mt5,
        position,
        volume: float,
        mt5_comment: str,
        tick_cache: dict[str, object],
    ) -> None:
        if position.symbol not in tick_cache:
            tick_cache[position.symbol] = mt5.symbol_info_tick(position.symbol)
        tick = tick_cache[position.symbol]
        if tick is None:
            raise MT5TradeServiceError(tr("signal.mt5_tick_unavailable", symbol=position.symbol))
        side_is_buy = position.type == mt5.POSITION_TYPE_BUY
        request = {
            "action": mt5.TRADE_ACTION_DEAL,
            "position": position.ticket,
            "symbol": position.symbol,
            "volume": volume,
            "type": mt5.ORDER_TYPE_SELL if side_is_buy else mt5.ORDER_TYPE_BUY,
            "price": tick.bid if side_is_buy else tick.ask,
            "deviation": self.settings.mt5_deviation,
            "magic": self.settings.mt5_magic_number,
            "comment": mt5_comment,
            "type_time": mt5.ORDER_TIME_GTC,
        }
        result = self._send_trade_request(mt5, request, mt5.symbol_info(position.symbol))
        self._ensure_trade_success(mt5, result)

    def _calculate_partial_close_volume(self, mt5, position, close_ratio: float) -> float | None:
        symbol_info = mt5.symbol_info(position.symbol)
        if symbol_info is None:
            raise MT5TradeServiceError(tr("signal.mt5_symbol_unavailable", symbol=position.symbol))

        volume_step = float(getattr(symbol_info, "volume_step", 0.0) or 0.0)
        volume_min = float(getattr(symbol_info, "volume_min", 0.0) or 0.0)
        if volume_step <= 0:
            raise MT5TradeServiceError(tr("signal.mt5_partial_invalid_step", symbol=position.symbol))

        position_volume = float(position.volume)
        requested_volume = position_volume * close_ratio
        tolerance = max(volume_step / 10_000, 1e-8)
        steps = math.floor((requested_volume + tolerance) / volume_step)
        normalized_volume = steps * volume_step
        if steps <= 0 or normalized_volume + tolerance < volume_min:
            return None

        remaining_volume = position_volume - normalized_volume
        is_full_close = abs(remaining_volume) <= tolerance
        if not is_full_close and remaining_volume + tolerance < volume_min:
            max_close_steps = math.floor(((position_volume - volume_min) + tolerance) / volume_step)
            normalized_volume = max_close_steps * volume_step
            if max_close_steps <= 0 or normalized_volume + tolerance < volume_min:
                return None
        return round(normalized_volume, self._volume_digits(volume_step))

    @staticmethod
    def _volume_digits(volume_step: float) -> int:
        step_text = f"{volume_step:.10f}".rstrip("0")
        return len(step_text.split(".", 1)[1]) if "." in step_text else 0

    @staticmethod
    def _format_volume(volume: float) -> str:
        return f"{volume:.8f}".rstrip("0").rstrip(".")

    @staticmethod
    def _format_percent(ratio: float) -> str:
        return f"{ratio * 100:.2f}".rstrip("0").rstrip(".")

    @staticmethod
    def _normalize_lot(value: float) -> float:
        try:
            lot = float(value)
        except (TypeError, ValueError):
            lot = 0.01
        return lot if lot > 0 else 0.01

    def _get_account_snapshot(self, mt5) -> Optional[AccountSnapshot]:
        info = mt5.account_info()
        if info is None:
            return None
        return AccountSnapshot(
            balance=float(info.balance),
            equity=float(info.equity),
            profit=float(info.profit),
            margin=float(info.margin),
            free_margin=float(info.margin_free),
            margin_level=float(info.margin_level),
            leverage=int(info.leverage),
            login=int(info.login),
            server=str(info.server),
        )

    def _get_positions(self, mt5) -> list[PositionSnapshot]:
        snapshots: list[PositionSnapshot] = []
        tick_cache: dict[str, object] = {}
        positions = mt5.positions_get() or []
        for position in positions:
            side = "buy" if position.type == mt5.POSITION_TYPE_BUY else "sell"
            current_price = self._resolve_live_price(
                mt5=mt5,
                symbol=str(position.symbol),
                order_side=side,
                fallback=float(position.price_current),
                tick_cache=tick_cache,
            )
            snapshots.append(
                PositionSnapshot(
                    ticket=int(position.ticket),
                    symbol=str(position.symbol),
                    order_side=side,
                    order_kind="market",
                    state="open",
                    volume=float(position.volume),
                    price_open=float(position.price_open),
                    price_current=current_price,
                    profit=float(position.profit),
                    comment=str(position.comment or ""),
                )
            )

        pending_orders = mt5.orders_get() or []
        for order in pending_orders:
            order_side, order_kind = self._map_pending_order_type(mt5, getattr(order, "type", None))
            if order_side is None:
                continue
            current_price = self._resolve_live_price(
                mt5=mt5,
                symbol=str(order.symbol),
                order_side=order_side,
                fallback=float(order.price_open),
                tick_cache=tick_cache,
            )
            snapshots.append(
                PositionSnapshot(
                    ticket=int(order.ticket),
                    symbol=str(order.symbol),
                    order_side=order_side,
                    order_kind=order_kind,
                    state="pending",
                    volume=float(order.volume_current),
                    price_open=float(order.price_open),
                    price_current=current_price,
                    profit=None,
                    comment=str(order.comment or ""),
                )
            )
        return snapshots

    @staticmethod
    def _resolve_live_price(mt5, symbol: str, order_side: str, fallback: float, tick_cache: dict[str, object]) -> float:
        if symbol not in tick_cache:
            tick_cache[symbol] = mt5.symbol_info_tick(symbol)
        tick = tick_cache[symbol]
        if tick is None:
            return fallback
        return float(tick.ask) if order_side == "buy" else float(tick.bid)

    @staticmethod
    def _map_pending_order_type(mt5, order_type) -> tuple[str | None, str]:
        mapping = {
            getattr(mt5, "ORDER_TYPE_BUY_LIMIT", object()): ("buy", "limit"),
            getattr(mt5, "ORDER_TYPE_SELL_LIMIT", object()): ("sell", "limit"),
            getattr(mt5, "ORDER_TYPE_BUY_STOP", object()): ("buy", "pending"),
            getattr(mt5, "ORDER_TYPE_SELL_STOP", object()): ("sell", "pending"),
            getattr(mt5, "ORDER_TYPE_BUY_STOP_LIMIT", object()): ("buy", "pending"),
            getattr(mt5, "ORDER_TYPE_SELL_STOP_LIMIT", object()): ("sell", "pending"),
        }
        return mapping.get(order_type, (None, "pending"))

    def _send_trade_request(self, mt5, request: dict[str, object], symbol_info):
        candidates = self._filling_mode_candidates(mt5, symbol_info)
        if not candidates:
            return mt5.order_send(request)

        last_result = None
        for filling_mode in candidates:
            candidate_request = dict(request)
            candidate_request["type_filling"] = filling_mode
            last_result = mt5.order_send(candidate_request)
            if not self._is_unsupported_filling_result(mt5, last_result):
                return last_result
        return last_result

    @staticmethod
    def _filling_mode_candidates(mt5, symbol_info) -> list[int]:
        modes = [
            getattr(mt5, "ORDER_FILLING_FOK", None),
            getattr(mt5, "ORDER_FILLING_IOC", None),
            getattr(mt5, "ORDER_FILLING_RETURN", None),
        ]
        modes = [int(mode) for mode in modes if mode is not None]
        if not modes:
            return []

        filling_flags = int(getattr(symbol_info, "filling_mode", 0) or 0) if symbol_info is not None else 0
        preferred: list[int] = []
        fok = getattr(mt5, "ORDER_FILLING_FOK", None)
        ioc = getattr(mt5, "ORDER_FILLING_IOC", None)
        return_mode = getattr(mt5, "ORDER_FILLING_RETURN", None)
        if filling_flags & 1 and fok is not None:
            preferred.append(int(fok))
        if filling_flags & 2 and ioc is not None:
            preferred.append(int(ioc))
        if filling_flags == 0 and return_mode is not None:
            preferred.append(int(return_mode))

        candidates: list[int] = []
        for mode in [*preferred, *modes]:
            if mode not in candidates:
                candidates.append(mode)
        return candidates

    @staticmethod
    def _is_unsupported_filling_result(mt5, result) -> bool:
        if result is None:
            return False
        retcode = getattr(result, "retcode", None)
        return retcode == getattr(mt5, "TRADE_RETCODE_INVALID_FILL", 10030) or retcode == 10030

    @staticmethod
    def _ensure_trade_success(mt5, result) -> None:
        if result is None:
            error_code, error_message = mt5.last_error()
            raise MT5TradeServiceError(tr("signal.mt5_order_send_failed", error=f"{error_code}: {error_message}"))

        retcode = getattr(result, "retcode", None)
        success_codes = {
            getattr(mt5, "TRADE_RETCODE_DONE", None),
            getattr(mt5, "TRADE_RETCODE_PLACED", None),
            getattr(mt5, "TRADE_RETCODE_DONE_PARTIAL", None),
            getattr(mt5, "TRADE_RETCODE_NO_CHANGES", None),
        }
        if retcode not in success_codes:
            comment = getattr(result, "comment", "")
            raise MT5TradeServiceError(tr("signal.mt5_order_send_failed", error=f"{retcode}: {comment}"))

    @staticmethod
    def _comment_matches(existing_comment: str, original_comment: str, mt5_comment: str) -> bool:
        candidate = str(existing_comment or "").strip()
        return candidate in {original_comment.strip(), mt5_comment.strip()}

    @staticmethod
    def _log(level: str, message: str) -> RuntimeLogEvent:
        return RuntimeLogEvent(
            timestamp=datetime.now().astimezone(),
            level=level,
            message=message,
        )
