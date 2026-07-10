from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from typing import Optional


@dataclass(frozen=True)
class ParsedSignal:
    source: str
    message_id: int
    received_at: datetime
    symbol: str
    action: str
    order_side: str
    order_kind: str
    price: Optional[float]
    sl: Optional[float]
    tp: Optional[float]
    comment: str
    raw_text: str
    closed_volume: Optional[float] = None
    remaining_volume: Optional[float] = None


@dataclass(frozen=True)
class RuntimeLogEvent:
    timestamp: datetime
    level: str
    message: str


@dataclass(frozen=True)
class RuntimeSignalEvent:
    signal: ParsedSignal


@dataclass(frozen=True)
class ListenerStateEvent:
    connected: bool
    message: str


@dataclass(frozen=True)
class RuntimeEvent:
    kind: str
    payload: RuntimeLogEvent | RuntimeSignalEvent | ListenerStateEvent


@dataclass(frozen=True)
class AccountSnapshot:
    balance: float
    equity: float
    profit: float
    margin: float
    free_margin: float
    margin_level: float
    leverage: int
    login: int
    server: str


@dataclass(frozen=True)
class PositionSnapshot:
    ticket: int
    symbol: str
    order_side: str
    order_kind: str
    state: str
    volume: float
    price_open: float
    price_current: Optional[float]
    profit: Optional[float]
    comment: str


@dataclass(frozen=True)
class DailyProfitSnapshot:
    day: date
    profit: float
    deals_count: int
    wins: int
    losses: int


@dataclass(frozen=True)
class TradeExecutionResult:
    signal: ParsedSignal
    success: bool
    status_code: str
    logs: list[RuntimeLogEvent]
    positions: list[PositionSnapshot]
    account: Optional[AccountSnapshot]
