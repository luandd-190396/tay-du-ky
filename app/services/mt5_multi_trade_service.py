from __future__ import annotations

import sqlite3

from app.config.settings import AppSettings
from app.services.mt5_account_service import MT5AccountConfig
from app.services.mt5_trade_service import MT5TradeService
from app.services.signal_models import ParsedSignal, TradeExecutionResult
from app.services.symbol_mapping_service import SymbolMappingService


def process_account_signal(
    settings: AppSettings,
    account: MT5AccountConfig,
    signal: ParsedSignal,
) -> tuple[MT5AccountConfig, TradeExecutionResult | None, str]:
    """Execute one account in its own process.

    The MetaTrader5 Python module keeps its terminal connection in process-global
    state, so separate processes are required when trading multiple terminals at
    the same time.
    """
    try:
        result = MT5TradeService(settings).process_signal(
            account.terminal_path,
            signal,
            SymbolMappingService.account_scope(account.account_key),
            account.default_lot,
        )
    except sqlite3.IntegrityError:
        return account, None, "signal.comment_alias_conflict"
    except Exception as exc:
        return account, None, str(exc)
    return account, result, ""
